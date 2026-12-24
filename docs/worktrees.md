---
name: worktrees
description: init-worktree seed recipe; migrate, sync_waffle_flags, seed_canonical_routes, set_example_route/_trip per session; dev credentials
status: current
last-reviewed: 2026-12-01
---

# Worktrees and DB seeding

Every Claude worktree is bootstrapped by `bin/init-worktree`, which runs
automatically via the `SessionStart` hook in `.claude/settings.json` (see
[`docs/claude-code-hooks.md`](claude-code-hooks.md) for every configured
hook). The script is idempotent — re-running it on a fully-configured
worktree is a no-op.

## Seed recipe

When `db.sqlite3` is absent the script runs five commands in order:

```bash
uv run python manage.py migrate --noinput
uv run python manage.py sync_waffle_flags --commit
uv run python manage.py loaddata eaws_CH eaws_AT eaws_FR eaws_IT
uv run python manage.py import_resorts --commit
uv run python manage.py seed_test_data --all --commit
```

The `sync_waffle_flags` step mirrors `bin/build.sh` and the Lighthouse
workflow, and it is load-bearing rather than tidy-up: waffle charges three
cold queries for a flag that has a DB row against one for a name it never
finds, so a worktree missing the manifest flags measures every monitored
page cheaper than any deployed environment and
`manage.py monitor_query_counts` fails against a perfectly correct
baseline. See [query-counts.md](query-counts.md).

The dataset is built from the FactoryBoy factories in `tests/factories.py` by
`seed_test_data` (the factory-based path that replaced the old
`loaddata test_data` JSON fixture). It covers the CH region/resort reference
data, the map-coverage and CH-4115 detail bulletin layer, a small
`Location`/`Favourite` set, five `Route`s (one synthetic, four canonical) and
the `Trip` planned off the synthetic one, and
the two named dev accounts (see [Dev credentials](#dev-credentials) — folded in from the former
`seed_dev_users` command via `SeedModel.USER`, so `--all` creates them and
`seed_test_data --include user` seeds just the accounts). `seed_test_data`
refuses to run when `DEBUG=False`; worktrees use development settings, so it is
safe.

**Why this instead of copying the main repo's DB?**

Copying the live dev DB produces a worktree whose data differs from CI's
seed environment. That divergence repeatedly broke the SNOW-13
query-count baseline (home=3/map=7 under CI fixtures, lower off a copied
dev DB), causing churn on SNOW-341 and SNOW-342. Seeding deterministically
from the factories guarantees every worktree is identical to CI's data
environment.

## On every session after the first

The first two commands above run again at every session start; the last
three never do (SNOW-997). A third command runs after them (SNOW-1023),
a fourth after that (SNOW-1273) and a fifth last (SNOW-1604):

```bash
uv run python manage.py adopt_squashed_migrations --commit
uv run python manage.py migrate --noinput
uv run python manage.py sync_waffle_flags --commit
uv run python manage.py seed_canonical_routes --commit
uv run python manage.py set_example_route --commit
uv run python manage.py set_example_trip --commit
```

`adopt_squashed_migrations` (SNOW-1739) moves a database built before the
migration squash onto it and does nothing after that. It refuses a database
that stopped short of the squash; delete `db.sqlite3` and the next session
reseeds it ([why](decisions/migrations-were-squashed-by-adoption.md)).

`migrate --noinput` and `sync_waffle_flags --commit` are idempotent and
authoritative, so they are safe to run unconditionally and they are what
keeps a worktree's database in step with its checkout. `loaddata`,
`import_resorts` and `seed_test_data` **insert** rows rather than
reconcile them, so re-running those would duplicate the seeded dataset
rather than refresh it — which is why the split exists at all.

`import_resorts` gives every sheet-pinned resort its pin `Location`
(`Resort.location`, SNOW-1144) as it creates the row, so a freshly seeded
database is complete. A worktree seeded **before** SNOW-1144 has resorts
whose pin is only the mirrored `latitude`/`longitude`: they stay on the map
through a transitional fallback (gone with SNOW-1147), but get no weather
and show no Forecasts section — run the one-time backfill once:

```bash
uv run python manage.py link_resort_locations --commit
```

`seed_canonical_routes --commit` is the reconciling version of the one
part of `seed_test_data` every worktree must hold: the dev user's four
canonical routes (`apps/routes/fixtures/canonical/`, SNOW-989). It creates
any the user lacks, matched on `source_filename`, through `create_route`,
and samples the terrain under any still unsampled. A worktree seeded before
SNOW-989 gains the routes at its next session, and one whose sampling
failed at seed time (no network) gets it retried. It is not run on the
seeding path, where `seed_test_data` has just created the routes. With no
dev user it reports that and changes nothing.

`set_example_route --commit` loads the onboarding example route ("Explore
an example route", `/routes/example/`) from its canonical fixture, so the
walkthrough works in every worktree. The example is user data — it is never
synced from production (see
[`reference-data-has-one-source-of-truth.md`](decisions/reference-data-has-one-source-of-truth.md))
— so each instance loads its own. Unlike `seed_canonical_routes` it also
runs on the seeding path, last, because `seed_test_data` does not set the
example. It prints `Example route up to date.` (`UP_TO_DATE` in the
command module) when the example is already set.

`set_example_trip --commit` (SNOW-1604) does the same for the sample shared
trip the homepage's Trips card opens (`/trips/example/`): the example
owner's Backside Mont Fort trip, from the canonical `mont-fort-backside.gpx`.
It runs after `set_example_route` on both paths and prints `Example trip up
to date.` when the example trip is already set.

Until SNOW-997 the whole recipe was gated on `db.sqlite3` being absent, so
it ran exactly once in a worktree's life. That is fine for a worktree left
alone: `showmigrations` compares the database against the migration files
in *that* worktree's tree, and both stay equally old. It breaks the moment
the checkout moves — a pull, a rebase, or a new branch off current main —
because migration files then arrive that the database has never seen and
nothing ever applies them. The symptom was either a `no such column` from
an unrelated-looking command, or no symptom at all and a
`monitor_query_counts` failure against a perfectly correct baseline.

The cost is four `manage.py` startups, roughly four to eight seconds, at
every session start. A session where nothing had to change prints
nothing: each command's output is captured, including the logging it
writes to stderr, and only a run that actually applied a migration,
changed a flag, reconciled a route or set the example says so. Output that matches no
command's "nothing to do" sentence is reported rather than swallowed, so a
reworded message upstream makes this noisy instead of making it silent
again. `seed_canonical_routes` prints `Canonical routes up to date.`
(`UP_TO_DATE` in the command module) when it has nothing to do. A canonical
route the terrain origin cannot answer for stays unsampled, so a worktree
without network announces the retry at every session until it succeeds.

## Compiled CSS

When `static/css/output.css` is absent the script builds it too:

```bash
npm install
npx @tailwindcss/cli -i ./src/css/main.css -o ./static/css/output.css --minify
```

`output.css` is a gitignored Tailwind build artifact, so it is not shared
across worktrees — each fresh worktree has to build its own. Without it the
page 404s the stylesheet and renders unstyled: any browser preview of a
fresh worktree shows a collapsed layout until the CSS is built.

The current Playwright e2e suite (`tox -e e2e`) passes with or without
`output.css` — those tests capture uncaught JS (`pageerror`), not layout,
so a missing stylesheet is harmless to them (see the "Known limitations"
note in [`docs/client-side-tests.md`](client-side-tests.md)). Neither CI
(`.github/workflows/e2e.yml`) nor the `tox -e e2e` env compiles the CSS.
Building it at init-time is about correct browser preview today, and about
not tripping up any future viewport-dependent e2e test — an unstyled,
collapsed page makes elements report as "outside the viewport" or as
intercepting clicks, producing failures whose message doesn't point at the
missing CSS.

To rebuild after editing `src/css/main.css`, either re-run the command above
or use the Tailwind watcher under "Running locally" in
[`AGENTS.md`](../AGENTS.md).

## Dev shell-cache bypass

A fresh worktree behaves oddly after a later `git pull` if the browser's
service worker is left to its own devices: the PWA shell (`static/js/sw.js`)
deliberately never calls `skipWaiting()`, so the previous worker stays in
control and keeps serving the previous `map.js` and friends out of its own
shell cache — the page looks up to date; the code running it is not.

Worktrees run `config.settings.development`, whose `SW_DEV_SHELL_BYPASS`
defaults to `True` (SNOW-585) — the service worker skips its shell cache
entirely in that case, so every reload serves current bytes off disk with no
manual DevTools step. Set `SW_DEV_SHELL_BYPASS=False` in the worktree's
`settings.ini` to opt back into ordinary caching for the whole worktree, or
use the checkbox on `/_sw-version/` (staff-only) to toggle it per-browser
without touching the file. Full rationale: [`docs/decisions/dev-bypasses-the-shell-cache.md`](decisions/dev-bypasses-the-shell-cache.md).

## Settings and the Bash sandbox

A worktree has no `.env`. `bin/init-worktree` writes a gitignored
`settings.ini` holding a throwaway `SECRET_KEY` and nothing else
(SNOW-1028); every other setting falls back to its default, which is all CI
runs on. python-decouple looks for `settings.ini` before `.env` and stops at
the first directory that holds either, so the file does two jobs: it gives
Django a key, and it stops decouple searching upward — a worktree lives
inside the main checkout, and with nothing of its own to find, decouple
would load the main `.env`.

The reason is the Claude Code sandbox. `.claude/settings.json` denies
`Read(**/.env)`, the sandbox applies that to Bash commands too, and a
worktree that symlinked the main `.env` (what the script did before) could
only boot Django by allowing every sandboxed command to read the real keys.
With `settings.ini` there is nothing secret in a worktree to allow, and
`uv run tox`, `uv run python manage.py …` and the pre-commit hooks all run
inside the sandbox.

What a worktree therefore runs without: the fivebar, Sentry, Météo-France,
Open-Meteo, MaxMind and what3words keys and the mail password. Pages render
from the seeded database; a feature that calls one of those services does
not reach it. Two ways to bring a value in:

- **One setting, one worktree:** add `NAME=value` under `[settings]` in that
  worktree's `settings.ini`. A `%` in a value must be written `%%`.
- **One command:** set it in the environment — `NAME=value uv run …`. The
  environment wins over either file.

The symlink to the main `.env` that an earlier run left is removed on the
next session. Any other `.env` in a worktree — a regular file, or a link
pointed somewhere else — is left alone and no `settings.ini` is written
beside it; sandboxed commands in that worktree then fail on the deny until
the file is removed. Which settings file holds what, and why:
[`.claude/README.md`](../.claude/README.md#which-file-a-setting-belongs-in).

## Pulling real data into a session

When the cloud environment sets `DATA_FEED_URL` and `DATA_FEED_V2_TOKEN`
(a token minted for `/api/data/v2/`), a session can seed its database from
the reference-data service (SNOW-1272):

```bash
uv run python manage.py pull_reference_data --commit                # estate + last 14 days
uv run python manage.py pull_reference_data --golden-week --commit   # estate + the golden week
```

The estate (places, passes, resorts) always comes whole; `--recent N` or
`--golden-week` picks the days of bulletins, day ratings and weather. It is
an explicit step, never part of the seed: the seed stays fixtures-first,
and a session without the token behaves exactly as before. The v1
`pull_production_data --commit`, with `DATA_FEED_TOKEN`, still works. Setting up the token:
[`data-feed.md`](data-feed.md#setting-up-a-cloud-dev-environment-snow-1254).

## Dev credentials

`seed_test_data` creates two well-known accounts (the `SeedModel.USER` layer).
They are anonymous-surface neutral — home/map are unauthenticated and do not
query users, so they do not shift the query-count baseline. The normal user also
owns the sample favourites.

| Role | Email | Password | Notes |
|------|-------|----------|-------|
| Superuser | `admin@snowdesk.dev` | `snowdesk` | Full `/admin/` access |
| Normal user | `dev@snowdesk.dev` | `snowdesk` | Verified account; owns the seeded favourites, including a CH-4115 (Martigny-Verbier) region pin |

The constants are defined in
`apps/bulletins/management/commands/seed_test_data.py` (`SUPERUSER_EMAIL`,
`NORMAL_USER_EMAIL`, `DEV_USER_PASSWORD`, `SUBSCRIBED_REGION_ID`).

## Force-reseed procedure

To wipe and rebuild the worktree DB from scratch:

```bash
rm db.sqlite3 && bin/init-worktree
```

Existing worktrees that were set up before SNOW-345 (when the script
copied `db.sqlite3`) keep their copied DB until manually reseeded using
the command above.

Worktrees seeded before the `sync_waffle_flags` step was added have a DB
whose flag rows predate the manifest, which fails `monitor_query_counts`
with a spurious *reduction*. Since SNOW-997 the next session start
reconciles that by itself, so this is only needed to fix one without
restarting the session:

```bash
uv run python manage.py sync_waffle_flags --commit
```

A reseed is not needed to get the canonical routes into a worktree seeded
before SNOW-989: since SNOW-1023 the next session start creates them. To
do it without restarting the session:

```bash
uv run python manage.py seed_canonical_routes --commit
```

## Seeded dataset coverage

`seed_test_data --all --commit` (run after `loaddata eaws_CH eaws_AT eaws_FR eaws_IT` and
`import_resorts --commit`) is the
dataset loaded by CI and by every fresh worktree. This section documents what it
contains so it can be relied on and extended safely.

### Record counts

| Model | Rows | Source |
|-------|------|--------|
| `regions.majorregion` | 9 | `eaws_CH` fixture |
| `regions.subregion` | 21 | `eaws_CH` fixture |
| `regions.microregion` | 149 | `eaws_CH` fixture |
| `regions.resort` | 164 | `resorts.tsv` via `import_resorts` |
| `bulletins.bulletin` | 39 | `seed_test_data` (10 grouped map-date + 29 CH-4115 detail) |
| `bulletins.regionbulletin` | 178 | `seed_test_data` |
| `bulletins.regiondayrating` | 178 | `seed_test_data` |
| `bulletins.bulletingrouping` | 10 | `seed_test_data` (one per multi-region map-date bulletin; the single-region CH-4115 detail bulletins get none — SNOW-1001) |
| `locations.location` | 7 | `seed_test_data` (5 pins + the trip's meeting point, minted by `create_trip`, + the CH-4115 centroid the weather seed links offline) |
| `weather.weather` | 49 | `seed_test_data` (a week of rows, today and six forward days, each with its own 24 hours as the fetcher writes them, for seven places: the five pins and the CH-4115 centroid — so the meteogram draws; SNOW-1108 — and the first CH-4115 resort's pin by slug, which `import_resorts` mints and the seed only reads, so the weather feed has two public places to measure; SNOW-768) |
| `favourites.favourite` | 6 | `seed_test_data` (5 point pins + 1 CH-4115 region pin, owned by the normal dev user) |
| `auth.user` | 2 | `seed_test_data` (superuser + normal dev user) |
| `accounts.account` | 1 | `seed_test_data` (the normal dev user's verified profile) |
| `routes.route` | 5 | `seed_test_data` (the synthetic track parsed from a generated GPX by `create_route`, plus the four canonical tracks under `apps/routes/fixtures/canonical/` — SNOW-989; all owned by the normal dev user) |
| `trips.trip` | 1 | `seed_test_data` (planned off the synthetic route by `create_trip`, dated a week ahead of the run) |

### Data coverage

- **Provider:** SLF-shaped payloads only. ALBINA and Météo-France are not
  represented.
- **Date span:** 1 April – 30 April 2026 (30 days). All dates fall in the
  spring off-season for Alpine snowpack; no mid-winter elevated-danger days
  are present.
- **Regions:** all 149 CH micro-regions are covered on a single date
  (2026-04-08, the "map reference date") — enough to render the choropleth
  map. Since SNOW-534 they are covered by **10 multi-region bulletins**, each
  spanning a contiguous group of up to 18 adjacent micro-regions, rather than
  one bulletin per region. That is the order of magnitude SLF issues for a
  real day, and it is what gives the L3 bulletin-boundary layer visible
  groupings to draw — with one bulletin per region every boundary traced a
  single micro-region ring.
- **Bulletin groupings:** one `BulletinGrouping` per MULTI-REGION bulletin —
  the ten map-date groups — dissolved by the same service the ingest path
  uses, so `/api/bulletin-groupings.geojson` returns real geometry and the
  boundary layer draws without a manual backfill.
  The single-region CH-4115 detail bulletins get none (SNOW-1001).
- **CH-4115 (Martigny-Verbier):** 30 bulletins, one per day of April 2026
  (29 single-region detail bulletins plus the grouped map-date one).
  This is the canonical bulletin detail URL
  (`/ch-4115/martigny-verbier/2026-04-08/`) used in manual testing.
- **Danger levels:** map-coverage bulletins are `moderate`; the CH-4115 detail
  month cycles `low`→`considerable` so the calendar shows a colour gradient.
- **Day structure:** all bulletins are `all_day` single-period. No split-day
  (am/pm separate) or banded (ALBINA-style elevation-band) bulletins.
- **Multi-problem days:** each bulletin carries a single `persistent_weak_layers`
  problem; wet-snow and dry/wet mixed days are absent.
- **Locations / favourites:** 5 `Location`s near Verbier, one `Favourite`
  per location, plus one CH-4115 region pin (the row a `Subscription`
  became — SNOW-802). All six are owned by the seeded normal dev user
  (`dev@snowdesk.dev`).
- **what3words addresses:** every seeded `Location` carries one, including
  the trip's meeting point — invented offline by `fake_address`, so the
  seed makes no outbound call (the same rule as the supplied elevations).
  They are FAKE and name nowhere. They exist because a real address needs a
  paid plan and an API key, so without them a developer switching the
  `what3words` flag on would see only coordinate pairs and no sign the
  feature is there. Turn it on with
  `python manage.py waffle_flag what3words --everyone` (or sign in as the
  superuser, whom the flag already targets).
- **Route / trip:** five `Route`s — an 8-point, 3.4 km / 700 m synthetic skin
  track above Verbier, plus the four canonical GPX tracks (SNOW-989; untimed,
  so their `started_at` / `finished_at` pair is null) — and one `Trip` planned
  off the synthetic one, all owned by the normal dev user. All go through the
  production services (`create_route` parses the GPX, `create_trip` copies the
  snapshot, mints the meeting point and writes the organiser's roster row), so
  the derived fields and the roster are the real ones rather than a factory's
  guess at them.

  **The trip is dated a week ahead of the run**, alone in a seed whose every
  other date is pinned to April 2026. A trip is filed by whether its day has
  passed and a share link's life is measured from that day, so a fixed past
  date would seed a trip filed under "Past" with a link already dead — the one
  state manual testing cannot use.
- **Accounts:** the superuser and the normal dev user (see
  [Dev credentials](#dev-credentials)).

### Known gaps

The following scenarios are not covered by the seed and require either a
locally fetched bulletin or additional setup. **Most of them are covered by the
golden week instead** — see [Golden week](#golden-week-real-cross-day-data)
below:

- ALBINA provider (multi-region, banded elevation danger, split-day) —
  *golden week*
- Météo-France provider (massif-level bulletins) — *golden week*
- High danger ratings (3 Considerable / 4 High / 5 Very high) — *golden week*
- Wet-snow problem days
- Split-day (morning/afternoon) danger profiles
- Off-season "no bulletin" regions
- `regions.RegionAlias` rows (SNOW-409) — the seed is CH-only and does not
  include them; some curated aliases target AT/IT regions that don't exist in a
  fresh worktree DB at all. To exercise `apps.mcp_server.resolvers.search_places`
  against the curated aliases (e.g. to reproduce a "Sitten" → CH-4121 style
  query locally), load the EAWS fixtures the alias rows' natural keys depend on
  first:

  ```bash
  uv run python manage.py loaddata \
      apps/regions/fixtures/eaws_CH.json \
      apps/regions/fixtures/eaws_FR.json \
      apps/regions/fixtures/eaws_AT.json \
      apps/regions/fixtures/eaws_IT.json \
      apps/regions/fixtures/region_aliases.json
  ```

### Golden week — real cross-day data

The factory dataset above is deliberately synthetic and CH-only, which makes
anything about behaviour *across* days untestable. For that, load the **golden
week** on top: seven consecutive real days (Mon 2026-02-09 → Sun 2026-02-15),
all three providers, selected from the committed `apps/bulletins/local_mirrors/`
archives.

```bash
uv run python manage.py loaddata eaws_CH eaws_AT eaws_IT eaws_FR
uv run python manage.py import_resorts --commit
uv run python manage.py seed_test_week --commit
```

Roughly 356 bulletins — SLF 144, ALBINA 51 (AT + IT), Météo-France 161 — with
morning *and* evening SLF issues on every day, all five danger levels, and a
real mid-week swing up to `very_high` on the Thursday and Friday. Use it when
testing the scrubber over real dates, the settled/unsettled cache boundary,
cross-border ALBINA bulletins, or any map design judgement that would otherwise
be made against a flat `moderate` blob.

It writes to different dates than the factory dataset (February rather than
April), so the two coexist in one database without colliding. Full command
reference: [`docs/management-commands.md`](management-commands.md#seed_test_week--load-the-golden-week-of-real-bulletins).

### Changing the dataset

The dataset shape lives in code, not a committed fixture:

- Bulletin coverage, the CAAML payload template, and the danger
  gradient are the module-level helpers in
  `apps/bulletins/management/commands/seed_test_data.py`.
- Row *values* come from the factories in `tests/factories.py`.

After changing either, re-run `monitor_query_counts` (read-only) to verify the
baseline (home=3, map=7) is unchanged. To refresh the region reference data
itself, use `dump_resorts_sheet --commit` (resort → MicroRegion mappings) or
`refresh_eaws_fixtures --commit` (EAWS MicroRegion boundaries).
