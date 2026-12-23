---
name: a-tendency-is-not-a-bulletin
description: SourceTendency, store_tendency, ingest_slf_tendencies — SLF's tendency bulletin has its own table, never a day's bulletin or rating
status: current
last-reviewed: 2026-12-23
---

# A tendency is not a bulletin

**SNOW-999.** SLF publishes a **tendency bulletin** for each region at 16:00,
with the evening bulletin. It is valid from 16:00 the next day to 16:00 the
day after, so it forecasts one day further ahead than any bulletin:
published on the 23rd, it forecasts the 25th. It carries a danger rating
with a subdivision (`+`, `=`, `−`) and one or two avalanche problems whose
`comment` is the whole hazard description.

**Decision.** A tendency is stored in its own ingest table,
`SourceTendency` (`apps/ingest/models.py`), and is never written as a
`SourceBulletin`. Nothing builds a render model for it.

* `ingest_slf_tendencies` (`apps/ingest/tendencies.py`) asks SLF's
  single-bulletin endpoint, `{SLF_API_BULLETIN_URL}/{lang}/json?activeAt=…`,
  for the bulletins in force 24 h from now. From any hour that instant lies
  inside the newest tendency's window. The list API the bulletin walk reads
  has not been seen to serve tendencies.
* It keeps what `is_slf_tendency` accepts and `store_tendency` writes each,
  keyed on its `bulletinID`, only when its `content_hash` changes, so a
  correction is updated in place and a re-fetch with no change writes
  nothing.
* `read_slf_tendency` reads the level with `_resolve_danger`, the rule the
  render model reads a bulletin's danger with, and stores it in
  `SourceDayRating`'s vocabulary: a rating key (`no_rating` included) and a
  subdivision `+`/`=`/`-`. The hazard text is the problems' comments,
  stripped, in feed order, joined by a blank line. Nothing else is done to
  the text, and it keeps the feed's language.
* `target_date` uses `target_day_for_valid_from`, the same date rule as
  `SourceDayRating`.
* The step runs inside `fetch_bulletins`' SLF source, through
  `BulletinSource.tendency_fn`. It runs after the walk's outcome is
  reported and before the `records_failed` raise, so a PARTIAL walk still
  collects it and a FAILED walk skips it. It is skipped for a window that
  ends before today, a base-URL override (`--local-mirror`) and the
  `SLF_API_LEGACY_URL` pin. It tallies `slf_tendency_created`/`_updated`/
  `_unchanged`/`_failed`, zeros included. A failed fetch, or a tendency
  that cannot be stored, fails the command's run. It leaves the SLF
  `PipelineRun` alone: that is the record of the bulletin-list walk.
* The v2 feed serves the rows at `/api/data/v2/tendencies/`, with no CAAML,
  and `pull_reference_data` copies them into a staging instance's own
  `SourceTendency`, matched on `bulletin_id`.

**Why.** Every reader of the day's state reads `SourceBulletin` and the
tables derived from it. `refresh_source_day_ratings` picks the
latest-`valid_from` bulletin whose target day is the day. The app's
`Bulletin`, `RegionBulletin` and `RegionDayRating` are applied from those
rows. The map, the calendar, alerts and the assistant tools all read them.
A tendency stored as a bulletin would be the latest bulletin for its target
day, so it would show a forecast for a day that has not happened as if it
were that day's rating. A separate table excludes it from all of that by
construction, so none of those readers needs an exclusion clause that a
future reader could forget.

**Consequences.**

* How a tendency is shown is a separate decision (SNOW-1506). Until then it
  is visible only in the admin (`SourceTendencyAdmin`) and on the feed.
* `_slf_item`'s `skipped_tendency` outcome in `apps/ingest/runs.py` stays,
  so a tendency never reaches `SourceBulletin` even if the list API ever
  serves one.
* ALBINA and Météo-France publish no separate tendency bulletin. Their
  "Outlook" block is part of the day bulletin and is not affected.
* Past tendencies are not backfilled (not part of SNOW-999). The endpoint
  answers for one instant, so collection starts with the first run that
  includes this step.

See also
[`the-slf-caaml-shape-is-detected-not-assumed-from-the-url.md`](the-slf-caaml-shape-is-detected-not-assumed-from-the-url.md)
(SNOW-1436, where tendencies were first recognised and held back).
