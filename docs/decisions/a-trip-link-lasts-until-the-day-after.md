---
name: a-trip-link-lasts-until-the-day-after
description: Trip link lifetime — share_expiry_for, end of the day after the trip or now + 24h; no Stop sharing; TRIP_SHARE_MAX_AGE_DAYS gone
status: current
last-reviewed: 2026-11-29
---

# A trip link lasts until the day after (SNOW-1584)

## Decision

**A trip's share link (`/trips/s/<token>/`) runs out on its own, a day
after the trip.** `share_expiry_for(trip, now)` in
`apps/trips/services/shares.py` sets `Trip.share_expires_at` when the link
is minted:

- **Shared before the trip's day**, it lasts until the end of the day after
  it: `datetime.combine(trip.date + 1 day, time.max, UTC)`.
- **Shared on the day or later**, it lasts 24 hours from the share.

Sharing again (`mint_trip_share`) rotates the token and applies the same
rule from the new moment, so a link shared after the day can be renewed.
The trip's date is anchored to UTC, as before: the trip records no
timezone, and the worst a fixed anchor costs is a few hours at one end.

**There is no Stop sharing.** The control, `trips:share_revoke` and
`revoke_trip_share` are gone, and so are Stop sharing the track,
`trips:track_share_revoke` and `revoke_track_share`. Rotating is the way to
kill a trip link early. `TRIP_SHARE_MAX_AGE_DAYS` is removed: there is
nothing left to configure.

A track link (Share track, a `TrackShare` row) keeps its lifetime: it has
no expiry
([a-track-share-is-its-own-revocable-row](a-track-share-is-its-own-revocable-row.md)).

## Why

**Nobody finds a Stop sharing link** (Hugo). A control that is never used
is chrome on every trip page, and a link that dies on its own does not
need one.

**The day after is when a trip link stops being useful.** The group opens
it before the day to see where and when to meet, on the day to find the
meeting place, and the day after to look at what they did. Until SNOW-1584
the link ran 30 days past the trip (`TRIP_SHARE_MAX_AGE_DAYS`), long after
the group needed it, so a link forwarded out of a group chat kept showing
the meeting place for a month.

**A link shared after the fact still has to open.** Measured from the date
alone, a link shared the day after a trip would be dead on arrival, so a
share on or after the day lasts 24 hours from the share.

## Consequences

- Links minted before SNOW-1584 keep their stored expiry; nothing is
  backfilled. The migration (`0013_trip_share_help_text`) rewords help text
  only.
- A dead link is still one 404, whether its token never existed, was
  rotated or ran out (`TripQuerySet.shared()`).
- Track shares revoked before SNOW-1584 keep answering 410 on the GPX
  Explorer; no new revoke can happen.
