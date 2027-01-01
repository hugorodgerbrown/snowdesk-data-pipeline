---
name: map-feeds-are-stored-encoded
description: Five map feeds are FeedBody rows of gzipped JSON — warm_map_feeds, MapFeed, stored_body, source_version, settled, checked_at
status: current
last-reviewed: 2027-01-01
---

# Map feeds are stored encoded

SNOW-1787.

## Decision

**The map's ratings, sub-levels, bulletin outlines, problem terrain and
weather are built when their data changes and stored as the bytes that are
sent.** Each answer is a `FeedBody` row: a feed, a day (null for the whole
season), a country (blank for all) and gzipped JSON with its `ETag`. A view
copies the row out in one query (`stored_body`, then `body_response`).

`warm_map_feeds --commit` writes the rows every five minutes and after each
`fetch_bulletins`. Each feed is declared as a `MapFeed` beside its payload
builder, in `apps/map/api.py` and `apps/map/problem_terrain.py`.

## Why

These answers were built on request and cached for five minutes, or an hour
for the season. The visitor who arrived after an expiry waited. On production
on 1 January 2027 the weather feed took 1.49 s, then 0.16 s from the cache;
the slowest tenth of season ratings took 4.6 s or more. The data behind them
changes a few times a day, and a past day's never.

## How a row is known to be current

`source_version` holds the feed's `version` and a digest of the row count and
newest `updated_at` of each table its builder reads. The count catches a
deleted row. The version is read before the build, so a write during one shows
at the next comparison.

- **Problem terrain** adds the sum of its bulletins' `render_model_version`:
  a render-model rebuild is an `UPDATE` that leaves `updated_at` alone.
- **Weather** is also built again once a row is an hour old, which bounds what
  a write of that kind could hide.
- **A changed answer shape** bumps `MapFeed.version`. Every row, settled ones
  included, is then built again after the deploy.

- **A render-model bump or switching the terrain tiles** moves problem
  terrain's `release`, which outdates its rows in the same way.

**Settled days are not compared.** A day before `earliest_mutable_date()` is
marked `settled` once its row has been built or compared. None settles within
15 minutes of a bulletin write, because a fetch catching up after an outage
moves that threshold past days it is still writing. A settled day is compared
again when one of its ratings is written: one query per run finds those days,
and every bulletin write and render-model rebuild writes ratings. That leaves
deleted ratings and outlines rewritten on their own
(`round_grouping_boundaries`), which need `warm_map_feeds --from <day>
--commit`.

## What happens when the job is late or stopped

- No row: the view builds the answer, stores it and sends it. An empty answer
  is sent without being stored, because `?d=` takes any date.
- A row unchecked for 15 minutes: the view compares it itself.
- A rebuild that fails: the view logs it and sends the row it has. Only a
  variant never stored can fail the request, as it did before.
- An outline for a settled day goes out `immutable`, so the view compares one
  the warm has not settled yet, however recently it was checked. While
  bulletins are being written, one the warm has not settled goes out with the
  5-minute header (SNOW-1789).
- A listed resort's first weather: the task that fetches it sets
  `weather_feed_stale_key`, and the next request to reach us rebuilds the row
  (Cloudflare may answer for up to five minutes first).
  `apps/weather` never touches `FeedBody`, so the import still runs one way.

## Alternatives considered

- **Warm the cache instead.** `DatabaseCache` culls entries when full, and an
  entry cannot say what it was built from, so each run would rebuild them all.
- **Build from the ingest service functions.** A bulletin write touches one
  region's answer in five feeds, hundreds of times a run, and `apps/bulletins`
  may not import `apps/map`.
- **Files on object storage.** A new dependency and credentials, for a saving
  that a shared edge cache gives as well.
