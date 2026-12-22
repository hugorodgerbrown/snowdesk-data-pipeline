---
name: feature-map
description: Feature map — docs/features.yaml registry of user-facing features, bin/render-feature-map, report-features skill, statuses
status: current
last-reviewed: 2026-12-22
---

# Feature map

One page listing everything a person can do with Snowdesk, grouped by what
they use it for, each feature marked **Live**, **Gated**, **Next** or
**Later**. It lives at
<https://claude.ai/artifact/ByLYQcC3QSUTunkPKyixBv> and is redrawn daily.

## Three sources, one owner each

| What | Source | Who keeps it |
|------|--------|--------------|
| Which features exist, their words, their group | [`docs/features.yaml`](features.yaml) | Every PR that adds, changes or removes something a person can do |
| Live or Gated, for a flagged feature | Production waffle flags (the Snowdesk Ops `feature_flags` tool) | The admin |
| Next or Later, for a planned feature | The Linear state of its `tickets` | The ticket workflow |

Live means in production. The registry is read at the commit production
serves (`build_info`'s `git_sha`), not at main: the PR that ships a feature
moves it to `live`, and main reaches production only with the next release.
A flagged feature is Live only while its flag is on for everyone. A planned
feature is Next while any of its tickets sits between Todo and Done (or in
Requires input): a Done ticket is merged and waiting for its release. The
file's header comment states every key.

## Why a registry in the repo

Hugo asked for the map to stay in sync (22 Dec 2026) and chose this over a
page that reads flags on open, or a daily re-inventory by Claude. Only a
registry catches a feature the moment it ships, because the PR that ships it
is the one that edits the file. A page reading live state cannot invent a
feature nobody wrote down, and a daily re-inventory makes a fresh judgement
each run, so the list drifts.

## What keeps it honest

- [`tests/bin/test_render_feature_map.py`](../tests/bin/test_render_feature_map.py)
  fails when a flag in `apps/core/fixtures/waffle_flags.json` is named by no
  feature, or a feature names a flag the manifest does not hold, and when an
  entry has an unknown key or a key on the wrong status.
- `bin/render-feature-map` warns when a planned feature's tickets are all Done
  or Canceled: it has shipped, so its entry moves to `live`.

## Redrawing it

The `report-features` skill (`.claude/skills/report-features/`) fetches the
flags and ticket states, runs the renderer and republishes the artifact in
place. A daily scheduled task runs it in routine mode. By hand:

    uv run python bin/render-feature-map --flags /tmp/flags.json \
        --tickets /tmp/tickets.json --release 115 --output /tmp/features.html

The rendered page is never committed, like the churn chart
([`churn-report.md`](churn-report.md)).
