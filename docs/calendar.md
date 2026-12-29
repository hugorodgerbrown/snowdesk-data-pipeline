---
name: calendar
description: RegionDayRating, day_rating policy, first_rated_date, the map's season ribbon (build_season_ribbon); the removed danger calendar
status: current
last-reviewed: 2026-12-28
---

# Calendar and RegionDayRating

`RegionDayRating` is a denormalised per-(region, date) rating table: the
map's choropleth, the map's season ribbon and the CSV export read it, so
no request reads per-day render models.

**The danger calendar is gone** (SNOW-1772, December 2026). The bulletin
page's "Calendar" button opened a month-shaped heatmap of the region's
days (SNOW-117, redrawn by SNOW-1158) in a slide-down sheet, loaded over
HTMX from `/partials/season/<region_id>/` and cached per language. It was
the only way in (the resort page lost its copy to SNOW-1431), and its
Help topic and component-library entries went with it. Git history holds
`_season_calendar.html`, `build_season_grid`, `build_season_months`,
`season_header` and `season_sheet.js` if it is ever wanted back. The
bulletin page now wears the map's header, and its own prev/next arrows
and swipe still step a day.

**The season ribbon** (`apps/public/season_calendar.py`,
`build_season_ribbon`) is what is left of the module: one `RibbonDay`
per day from the region's first rated day (a source bulletin and a
rating other than `no_rating`, SNOW-1431,
[`decisions/date-windows-follow-the-data.md`](decisions/date-windows-follow-the-data.md))
through today, coloured by the day's peak. It docks beside the map's
scrubber and is never empty: a region with no rated day gets today alone.

**Model**: `apps.bulletins.models.RegionDayRating` — one row per
`(region, calendar day)` with:
- `min_rating` / `max_rating` — `Rating` `TextChoices`
  (`no_rating`, `low`, `moderate`, `considerable`, `high`, `very_high`).
  Equal on uniform days, unequal on variable days.
- `min_subdivision` / `max_subdivision` — the `+` / `-` / `=` suffix
  from the source bulletin's aggregate `danger.subdivision`, carried
  through as stored, or `""` when the bulletin has none.
- `am_rating` / `pm_rating` (+ `am_subdivision` / `pm_subdivision`,
  SNOW-291) — the morning and afternoon peaks when the bulletin carries
  both `all_day`/`earlier` and `later` traits; `None` on uniform days.
- `source` — the chosen bulletin's `render_model["source"]`, and
  `bands` — the per-elevation-band breakdown for ALBINA bulletins
  (`[{band_id, label, rating_key, time_period}, …]`, SNOW-292), else
  `None`.
- `source_bulletin` — FK to the chosen `Bulletin` (nullable on
  `no_rating` days).
- `version` — `DAY_RATING_VERSION` at compute time (currently 10); bump
  the service constant when the aggregation policy changes. v9 changed no
  policy: it fixed the subdivision columns, which v8 and earlier stored as
  `""` on every row (SNOW-1054). v10 (SNOW-1437): a bulletin whose render
  model carries no rating (`danger.key == "no_rating"`, from a CAAML with
  no valid `dangerRatings`) rates the day `no_rating` with no source
  bulletin. v9 rated it low / low, so the map and the old calendar showed level 1
  for a region SLF had not assessed.
- `unique_together = (region, date)`; ordering `["-date", "region__region_id"]`.

**Aggregation policy** (v8 — see the module docstring of
`apps/bulletins/services/day_rating.py`). Since SNOW-1270 the selection
and the write are the app's (`recompute_region_day`), and reading the
chosen bulletin is the service's: `rate_render_model` and
`target_day_for_valid_from` in `apps/ingest/normalise/day_rating.py`. The
service also rates every (region, day) itself (`SourceDayRating`, served
at `/api/data/v2/day-ratings/`), and an instance copies those ratings
(`apply_day_rating_item`) over its own when the rule versions match, so
every instance shows the service's numbers:
- For day X, pick the single bulletin whose `target_date` equals X with
  the latest `valid_from`. Morning-of-X (hour < 12) naturally wins over
  prior-evening-of-(X−1) (hour ≥ 12) because its `valid_from` is later.
  Evening-of-X (hour ≥ 12) targets X+1 and is excluded. `target_date` is
  a stored column populated at ingest by `target_day_for_valid_from`.
- `min_rating` / `max_rating` are then resolved in this precedence
  order, within that one bulletin:
  1. **Elevation-band split** (SNOW-293): two or more
     `render_model["danger"]["ratings"]` entries with `period="all_day"`
     and distinct `key` values → lowest band key / highest band key.
  2. **Afternoon-elevated time split**: `morning_levels` from traits
     with `time_period in ("all_day", "earlier")`, `afternoon_levels`
     from `later` traits; if `max(afternoon) > max(morning)` →
     `min = max(morning)`, `max = max(afternoon)`.
  3. **Headline fallback**: both equal the bulletin's aggregate
     `render_model["danger"]["key"]`.
- `am_rating` / `pm_rating` are set whenever both trait buckets are
  non-empty, regardless of whether the afternoon is higher.
- Empty traits (quiet day) → the band-split check still runs (it reads
  `danger.ratings`, not traits); otherwise both fall back to the headline
  key.
- Malformed render model (empty dict; neither `danger` nor `traits`) →
  `no_rating`.
- Only qualifying bulletins are considered: `render_model_version >=
  RENDER_MODEL_VERSION` (v0 error sentinels excluded).

**Ingest hook**: `upsert_bulletin` calls
`apply_bulletin_day_ratings(bulletin)` inline after the render model is
built — never via `post_save`. Failures are logged and ingest continues
(the bulletin is still stored; the rating picks up on the next
rebuild). On an update, `upsert_bulletin` first captures the stored row's
`(region, day)` pairs with `day_rating_pairs` and passes them as
`prior_pairs`, so a correction that drops a region or moves off a day
reconciles the rating it leaves behind (SNOW-1168).

**Rebuild**: `rebuild_render_models` enqueues one task per bulletin
(SNOW-1346), and each task recomputes the day ratings of every
`(region, day)` its bulletin governs, in the same transaction as the
rebuild and after locking those rating rows, so sibling bulletins' tasks
settle on the right rating in any order
([why](decisions/day-ratings-are-recomputed-inside-each-rebuild-task.md)).
Pass `--skip-day-ratings` to suppress that step when you only want to
refresh the render models (e.g. debugging a render-model bug without
touching the ratings). `recompute_day_ratings` enqueues a recompute of
the table's stale rows on its own (`--all` for every row).
