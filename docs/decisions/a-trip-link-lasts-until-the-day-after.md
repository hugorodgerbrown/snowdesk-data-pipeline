---
name: a-trip-link-lasts-until-the-day-after
description: Trip link lifetime — share_expiry_for, end of the day after or now + 24h; Stop sharing in the Shared trip band (revoke_trip_share)
status: current
last-reviewed: 2026-11-30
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

**Stop sharing is back, as a band (SNOW-1596).** SNOW-1584 removed the
control, `trips:share_revoke` and `revoke_trip_share`, with Stop sharing
the track. SNOW-1596 restores both revokes behind the **Shared trip band**
(`trips/partials/_trip_share_band.html`): full width under the site bar
on the trip page, the organiser's alone, with a "Shared trip" row while
the trip's link is live and a "Shared track" row while the track's is,
each with its own Stop sharing. `revoke_trip_share` nulls `share_token`
and `share_expires_at`, so the old link answers as any dead trip link
does. Rotating still kills a link too. `TRIP_SHARE_MAX_AGE_DAYS` is
removed: there is nothing left to configure.

A track link (Share track, a `TrackShare` row) keeps its lifetime: it has
no expiry
([a-track-share-is-its-own-revocable-row](a-track-share-is-its-own-revocable-row.md)).

## Why

**Nobody finds a Stop sharing link** (Hugo). A control that is never used
is chrome on every trip page, and a link that dies on its own does not
need one. SNOW-1596 brings the control back where it can be found: a
full-width band at the top of the trip page, shown only while a link is
live, so the organiser sees at a glance that a link is out and can turn it
off (the approved option A of the 29 November 2026 page audit).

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
  rotated, revoked or ran out (`TripQuerySet.shared()`).
- A revoked track share answers 410 on the GPX Explorer; since SNOW-1596
  the band's Shared track row revoked one again. SNOW-1733 replaced Share
  track with Share line ([a-line-has-one-permanent-link](a-line-has-one-permanent-link.md)):
  the band's row is "Shared line", shown to anyone on the trip.
