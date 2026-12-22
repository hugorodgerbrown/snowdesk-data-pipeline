---
name: report-features
description: >
  Redraw the Snowdesk feature map — every user-facing feature from
  docs/features.yaml, marked Live / Gated from the production flags and Next /
  Later from Linear — and republish it to the existing Snowdesk feature map
  Artifact. Use when the user says "refresh the feature map", "update the
  feature map", "what's live", or asks what Snowdesk can do today. Also used
  by a daily Routine — when invoked with `routine` (or `daily` /
  `--no-approval`) in the args, runs end-to-end with no approval gate. Do NOT
  use to add or change a feature's entry (edit docs/features.yaml in the PR
  that ships it) or for the churn chart (`report-churn`).
user-invocable: true
allowed-tools: Bash, Read, Artifact
---

# Feature map

One artifact, republished in place. What the features are comes from
[`docs/features.yaml`](../../../docs/features.yaml); which state each is in
comes from production and Linear on the day. Background:
[`docs/feature-map.md`](../../../docs/feature-map.md).

## The one rule that matters

**Never hand-edit the page.** A wrong word or a missing feature is fixed in
`docs/features.yaml`, through a PR; a wrong status is fixed at its source (the
flag in the admin, the ticket in Linear). The rendered HTML is never committed.

## The artifact

    https://claude.ai/artifact/ByLYQcC3QSUTunkPKyixBv
    slug 58d914a2-0602-4568-9050-c85508ee585d, title "Snowdesk feature map"

If it is ever lost, list artifacts by that title and correct this file rather
than publishing a second one.

## Steps

1. **Production's build.** Call the Snowdesk Ops (production, not STAGING)
   `build_info` tool and note `git_sha` and `release`. Call `feature_flags`
   and write its JSON answer, unchanged, to `/tmp/flags.json`.

2. **The registry production serves.** Live means in production, and main
   runs ahead of it until the next release, so read the registry at
   production's commit, and keep the renderer from main (an older renderer
   may lack fixes that are themselves waiting for a release):

       git fetch origin --quiet && git show <git_sha>:docs/features.yaml > /tmp/features.yaml

   If that fails because `docs/features.yaml` does not exist at that commit,
   production predates the registry: stop and say so rather than rendering
   main.

3. **Ticket states.** List the tickets the registry names:

       uv run python -c "import yaml;d=yaml.safe_load(open('/tmp/features.yaml'));print(sorted({t for g in d['groups']+d['behind_the_scenes'] for f in g['features'] for t in f.get('tickets',[])}))"

   Read them from Linear (`RetrieveEntities`, ten at a time, `identifier` and
   `status`) and write `{"SNOW-999": "Ready for dev", ...}` to
   `/tmp/tickets.json`.

4. **Render** to a temporary path:

       uv run python bin/render-feature-map --registry /tmp/features.yaml \
           --flags /tmp/flags.json \
           --tickets /tmp/tickets.json --release <release> \
           --output /tmp/features.html

   It prints the feature count to stderr, and a `warning:` line for anything
   the registry should change.

5. **Republish in place.** Read the artifact first (its current version),
   then publish `/tmp/features.html` as `index.html` to the slug above, with
   that version as the base. Do not pass a title.

6. **Report what moved**, in two or three sentences: the four counts, any
   feature whose status changed since the last run (compare against the page
   you read in step 5), and every `warning:` line. Finish with the URL.

## Modes

### Interactive mode (default)

A human asked. Run steps 1–6. Republishing a generated page is reversible, so
there is no approval gate. If there are warnings, offer the registry fix as a
PR in one line.

### Routine mode

The args contain `routine`, `daily` or `--no-approval`, or the first message is
a scheduled-task header.

- **No human is watching.** If any of steps 1–4 fails, stop and say so; never
  publish a page drawn without flags or tickets.
- **Write only to `/tmp`.** Do not edit the registry, open a PR or touch
  Linear. A warning is reported, and a human fixes the registry.
