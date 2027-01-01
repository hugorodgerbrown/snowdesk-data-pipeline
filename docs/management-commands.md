---
name: management-commands
description: Commands — RegisteredCommand / CommandRun, fetch_*, purge_*, backfill_*, make_tours, prepare/publish_social_briefing
status: current
last-reviewed: 2027-01-01
---

# Management commands

`fetch_bulletins` is the single entry point for fetching avalanche bulletins
from all supported providers (SLF, ALBINA, and MeteoFrance). It
supersedes the old `fetch_data`, `backfill_data`, and
`fetch_euregio_bulletins` legacy commands and follows the design rules
below (read-only by default; opt in to writes with `--commit`).

## Design rules

These rules apply to **every** new or refactored management command.
Existing commands that pre-date these rules are being migrated; don't
copy their old shape when adding new ones. (The headline rules are
summarised in AGENTS.md; this is the full contract. Rationale:
[`dry-run-default-commands`](decisions/dry-run-default-commands.md).)

1. **Sensible defaults — runs with no arguments.** The bare invocation
   (`uv run python manage.py <name>`) must do the most useful thing
   for the common case. Required positional arguments are a smell —
   prefer optional flags with defaults derived from context (current
   date, settings, etc.).

2. **Never alter data by default — dry-run is the default.** A command
   invoked with no arguments must not write to the database, send mail,
   or call out to a paid/rate-limited external service. The user (or a
   script) must take an **explicit** step to commit changes.

   **Without `--commit`, summarise the impact; don't narrate the run**
   (Hugo, 20 Dec 2026; first applied in SNOW-1703). The read-only run
   prints one summary, by type: how many rows it would create, update,
   delete or leave alone. It prints no countdown line per row; those
   belong to a `--commit` run, or to `--verbosity 2` when debugging a
   preview. A command may still read and compare to know those numbers.
   Existing commands adopt this when they are next changed.

3. **Pick one of the two safe shapes** — be consistent within a command:

   **Option A (preferred for new commands): explicit `--commit`.**
   Drop `--dry-run` entirely. The command is read-only by default;
   passing `--commit` is the only way to persist changes.

   **Option B: keep `--dry-run`, but require confirmation when absent.**
   Prompt the user (`Proceed? [y/N]`) before writing when `--dry-run`
   is not passed. For unattended runs (cron, APScheduler, CI), accept
   a `--no-input` flag that skips the prompt. Production callers must
   pass `--no-input` explicitly — never default it on.

   Don't mix shapes within one command.

4. **Always implement `--verbosity`** (Django gives this for free via
   `BaseCommand` — just respect it in log calls).

5. **Exit non-zero on failure.** Any unhandled error, or a partially
   failed batch (`records_failed > 0`), must surface as a non-zero exit
   so cron/CI can detect it.

   **Log a failure at ERROR once, where it starts** (SNOW-1425). Every
   ERROR log becomes a Sentry event, so a layer that only passes a failure
   on logs it at WARNING. When the cause is already logged at ERROR (as
   `PipelineRun.mark_failed` does), raise
   `apps.core.command_errors.ReportedCommandError` rather than a plain
   `CommandError`. It is still a `CommandError`, so the exit stays non-zero
   and the register still records the run as FAILED. A caller that catches
   it logs at WARNING.

6. **Stream a growable queryset — never materialise it, and count down as
   you go, naming each row (SNOW-602, SNOW-1054).** A plain `for obj in qs:` loads every matching row
   into memory before the loop body runs once — invisible on a dev
   database, fatal on a production-sized table. Use the shared helpers in
   [`apps/core/command_iteration.py`](../apps/core/command_iteration.py)
   at every call site rather than hand-rolling the loop:

   - **`iterate_rows(cmd, queryset, *, verbosity, describe,
     chunk_size=None)`** — the default. Orders `queryset` by `-id` and
     streams it via `.iterator()`, printing `<id> <label>` for each row
     before yielding it, so stdout reads as a countdown to 1 that also
     says what each row is. `describe(row)` returns the label and is
     **required**: an id alone means nothing to the operator watching the
     run. Pick what they would recognise — `Bulletin.row_label`
     (`SLF 2026-01-20 <bulletin_id>`), a region code, `Location.to_string`,
     a resort name. The label must read only fields the queryset already
     loaded; a label that follows a foreign key costs a query per row. A
     `values_list` queryset must list `"id"` first, since a tuple has no
     `.pk`. Descending id order also means a row created mid-run sorts
     *ahead* of the cursor and is never re-visited. Pass `chunk_size`
     whenever the queryset carries a `prefetch_related` — Django raises
     without it.
   - **`countdown(cmd, items, *, total, verbosity, label, describe=None)`**
     — for a loop whose unit of work is a derived value with no primary
     key of its own (e.g. a `(region, date)` pair from a `values_list`).
     Prints `"N <label> remaining"` per item instead of a descending id,
     followed by `describe(item)` when given — pass it whenever the item
     can name itself (`backfill_weather` prints the station and its
     block); `total` is typically a `.count()` taken before streaming
     `items`.

   Streaming the queryset is only half of bounded memory. Whatever a run
   **accumulates** across rows must stay small too. `rebuild_render_models`
   streamed its bulletins but gathered every (region, day) pair it touched
   into a set for the day-rating refresh that follows, and each pair held
   a full `MicroRegion` with its boundary polygon — on course for ~2 GB
   over a full-season rebuild (SNOW-1054). Accumulate primary keys, or
   instances loaded with only the fields the later step reads, never full
   rows. Slim the load where it happens: a streamed queryset that prefetches
   a relation must prefetch a slim queryset (a `Prefetch` whose queryset is
   `.only()` the fields read), because chaining `.only()` onto an already-prefetched
   manager bypasses the cache and queries once per row.

   Never hand-roll OFFSET/LIMIT batching to page through a queryset —
   re-querying a slice of the *same* filtered queryset on every page is
   O(n²), and if the loop body mutates the column the queryset filters on
   (rewriting an id, flipping a status flag), a row can drop out of a
   later page's slice and silently never be visited.

   Two exemptions, each carrying an inline `# SNOW-602 exempt: …` reason
   rather than silent divergence:

   - **Derived non-row unit of work** — the unit has no id, so `countdown`
     replaces the `-id` half of the rule (`backfill_weather`'s station-blocks
     are the reference example).
   - **stdout is carrying a data artefact, not log output** — a command
     that defaults to writing e.g. CSV to stdout must not interleave
     countdown lines into it. Keep the export's own row ordering (it's the
     contract, not `-id`) and only emit the countdown when an explicit
     `--output PATH` flag redirects the data elsewhere, freeing stdout
     (`export_day_character_csv` is the reference example).

   Bounded curated-data tables (a few hundred rows — `Resort`, EAWS region
   fixtures), commands with no queryset at all (fixture builders, seeders,
   provider-API fetchers), and commands with no queryset loop (flag sync,
   query-count monitor, the scheduler, one-shot dev/ops commands) are
   exempt outright — mark the exemption inline, don't just leave the loop
   as `for x in qs:` unexplained.

7. **A bulk update is one task per row, enqueued by `enqueue_each`
   (SNOW-1345, SNOW-1346, SNOW-1397).** A command whose work is thousands
   of independent row updates — a backfill, a rebuild, a clean-up —
   enqueues one `django_tasks` task per row and returns in seconds, rather
   than holding a shell for an hour. Write it with
   [`apps/core/command_tasks.py`](../apps/core/command_tasks.py), not a
   hand-rolled loop; it holds Hugo's five rules (3 Nov 2026) in one place:

   - **`enqueue_each(command, rows, task, *, args, describe, commit,
     verbosity, tally_as="enqueued", limit=0, pace=None, chunk_size=None)`**
     streams `rows` through `iterate_rows`, enqueues `task(*args(row))` per
     row (a read-only run counts only) and tallies `tally_as`,
     `already_queued` and `failed`, zeros included. `rows` is the
     candidates: the rows still needing work, so a run that stops early
     leaves the rest for the next.
   - **The task** takes a primary key, never the row; re-reads it; returns
     early when it no longer needs work; and writes in one transaction. It
     runs at `BULK_TASK_PRIORITY` (−50) or lower, behind alert emails and
     pushes on the same queue — `enqueue_each` refuses one above it.
   - **No duplicates.** A row whose task is already waiting (`READY`, same
     task and arguments) is skipped and counted `already_queued`. The ops
     server's one-at-a-time guard sees a queued *command*, never the row
     tasks a finished one left behind.
   - **Pacing.** A task that calls an outside service is registered with
     `calls_outside(task)`, and `enqueue_each` refuses it without `pace`.
     On the database backend (production) task *i* is enqueued with
     `run_after = start + i × pace`, which spreads the queue out; under
     `ImmediateBackend` (dev, test, staging) the tasks run inline and the
     helper sleeps `pace` between them. The stagger is not a rate limit on
     its own (overdue tasks become due together), so the task also calls
     `wait_for_slot(service, pace)` just before it calls out: two calls
     never start closer than `pace`. Pass the pace to the task as an
     argument and expose it as `--delay`.
   - **The breaker.** On a 429 or an outage the task calls
     `back_off(service, seconds)`; every later task checks
     `backing_off(service)` first and returns without writing, leaving its
     row a candidate.
   - **MCP runnable.** A command that calls `enqueue_each` sets
     `mcp_runnable = True`; `tests/core/test_command_tasks_guard.py` fails
     one that does not.

   Reference: `render_ski_tours` (an outside task, paced, with a breaker)
   and the two render-model rebuilds. Why:
   [decisions/bulk-commands-enqueue-each-row.md](decisions/bulk-commands-enqueue-each-row.md).

## The command run register

Every project command inherits `apps.core.command_register.RegisteredCommand`
rather than `BaseCommand` (SNOW-1189), and every run — dry run or `--commit`,
from a shell, the scheduler, the build or `call_command` — becomes one
`CommandRun` row: the arguments (secrets redacted), the mode, start and end
time, status, exit code, named record counts, the last 16 KB of output, the
traceback of a failure, who ran it and where, and the git SHA and release
number of the build. Read it in the admin under **Core → Command runs**.
Why it is a base class and not the django-command-log package:
[decisions/every-command-run-is-registered.md](decisions/every-command-run-is-registered.md).

What a command author does:

- **Inherit it.** `class Command(RegisteredCommand):` — the import is
  `from apps.core.command_register import RegisteredCommand`.
  `tests/core/test_command_register_guard.py` fails a project command that
  subclasses `BaseCommand` directly.
- **Count what changed.** Call `self.tally("relinked")` (or
  `self.tally("relinked", n)`) as records change — in a dry run, as they
  WOULD change. Tally every outcome, zeros included, so a dry run's row and
  a commit run's row compare key for key. A `failed` count above zero makes
  the run `PARTIAL`, whether it then returns or raises `CommandError`.
  Every command named `backfill_`, `compute_`, `fetch_`, `fill_`,
  `import_`, `link_`, `prune_`, `purge_`, `refresh_`, `rekey_`, `relink_`,
  `sync_` or `uppercase_` must tally (SNOW-1190); the guard test fails one
  that does not.
- **Change nothing else.** Exit codes, output and transactions are as
  before; the row is written around the command, never inside it.
- **Opt out only for a reason.** `record_runs = False` with a comment saying
  why; today only `run_scheduler`, which never finishes.
- **Keep credentials out.** A command whose output is a credential sets
  `capture_output = False`: the run is still recorded, its output is not.
  Today `mint_vapid_keypair` and `dev_magic_link`; the guard test pins the
  list. (`mint_mcp_token` prints a token too, but it is mcp-auth's command,
  not a project one, so it is not registered at all.)

What an operator does: set `SNOWDESK_OPERATOR=<your name>` in the shell
before running a command against a deployed environment. A Render shell runs
everyone as the same OS user, so without it the row cannot say who ran it.
`SNOWDESK_INVOKED_VIA` is set by `run_scheduler` (`SCHEDULER`) and
`bin/build.sh` (`BUILD`); a run with neither is `SHELL` from `manage.py`, or
`CALL_COMMAND` from code. A run started from the ops MCP server is `MCP`,
with the staff account as its operator and the `reason` and `task_id` it
was queued with.

### Running a command from the ops MCP server

A command with `mcp_runnable = True` can be started by a staff account from
the ops MCP server's `run_command` tool, without a Render shell. The tool
queues one `run_command_task` on the task worker (`db_worker`) and returns
its task id at once; `get_command_task` follows it to the register row. A
dry run unless the caller passes `commit: true`; `--commit` itself, Django's
`--settings` / `--pythonpath` and every option naming a server file are
refused; a command already queued or running is not started again; and an
environment whose tasks run inline (staging, dev) refuses outright. Full
contract: [`mcp-server.md`](mcp-server.md#running-commands); why:
[decisions/a-remote-command-runs-on-the-task-worker.md](decisions/a-remote-command-runs-on-the-task-worker.md).

Set the attribute only on a command that finishes in minutes — the worker
that runs it is the one that sends email — so a long job enqueues one task
per row and returns (rule 7). `tests/core/test_command_register_guard.py`
pins the list, so adding one is a deliberate edit.

## Operational requirements

Eleven scheduled jobs run on the worker: two keep the public site in sync
with upstream data, one sweeps up the weather history they missed, one
mirrors the curated estate into the reference-data service, one imports
swisstopo's ski-touring map into it, three
delete or close rows past their useful life, two fill a derived column, and
one is a read-only detector. All eleven
are driven by the `snowdesk-scheduler` Render Background Worker, which
runs `python manage.py run_scheduler` and uses APScheduler (SNOW-238) to
fire the jobs on their cron schedules. Each job runs its command in a child
process, `python manage.py <command>`, so the memory a run takes is handed
back when it exits (SNOW-1565,
[why](decisions/scheduled-jobs-run-in-child-processes.md)).
The schedule is declared in [`schedule.py`](../schedule.py) at the repo root
and documented in [`render.yaml`](../render.yaml). The ten writing jobs run
with `--commit` so they actually persist; the eleventh runs `--check` and writes
nothing. All eleven exit non-zero on failure so a missed run is visible in the
worker logs.

| Job | Command | Cadence | Purpose |
|-----|---------|---------|---------|
| Bulletin ingestion | `fetch_bulletins --source slf albina meteofrance --commit` | `2,7 * * * *` (every hour at :02 and :07 UTC — off the top of the hour, SNOW-1380) | Fetches the latest bulletins from all three providers. Walks from each source's latest stored `valid_from` day up to today (UTC), so a missed run self-heals on the next invocation. Météo-France starts at yesterday at the latest and reads past days from the BRA archive (SNOW-1538). ALBINA starts no more than 3 days back, so an off-season run does not walk every day since spring (SNOW-1566). |
| Weather ingestion | `fetch_weather --commit` | `0 0,6,12,18 * * *` (four times a day, on the hour UTC) | Fetches today's Open-Meteo forecast for every curated location, through the weather service (SNOW-1253). Four runs because a location has no live on-demand fetch behind its page render the way a bulletin region does — the scheduled batch is the only thing keeping today's row current. |
| Weather history sweep | `backfill_weather --commit` | `20 * * * *` (hourly, at :20 UTC) | One budgeted sweep of the missing past `Weather` days, newest fortnight first (SNOW-1245). The budget is this hour's share of what `fetch_weather` leaves of Open-Meteo's free daily quota, so the two never throttle each other; each run resumes where the last stopped, and a run with nothing missing issues no request. Since SNOW-1399 it plans and enqueues one task per station-block, and a 429 or an outage (timeout, refused connection, 5xx) opens the `open-meteo` breaker. |
| Reference-data mirror | `mirror_reference_data --commit` | `40 * * * *` (hourly, at :40 UTC) | Copies the curated places, passes and resorts into the reference-data service's `SourceLocation`, `SourcePass` and `SourceResort`, which the v2 data feeds serve (SNOW-1271). Hourly so an edit in the resort sheet or the map-admin overlays reaches the feed within the hour; database-only, and a run with nothing changed writes nothing. |
| Ski-touring import | `import_ski_tours --commit` | `30 2 * * 1` (weekly, Mondays 02:30 UTC) | Downloads swisstopo's ski-touring GeoPackage, makes the service's `SourceSkiSegment` and `SourceSkiTour` equal it and applies what changed to `SkiSegment` and `SkiTour` (SNOW-1276). Weekly because swisstopo releases the data about once a year; a run against an unchanged release writes nothing. |
| Wildlife rest-zone import | `import_rest_zones --commit` | `50 2 * * 1` (weekly, Mondays 02:50 UTC) | Fetches FOEN's wildlife rest zones from geo.admin canton by canton, makes the service's `SourceRestZone` equal them and applies what changed to `RestZone` (SNOW-1263). All or nothing: a canton that fails writes no zone. Switch `schedule_import_rest_zones`. |
| Bulletin alerts | `send_bulletin_alerts --commit` | `10 * * * *` (hourly, at :10 UTC, after the :02/:07 fetch) | Sends each opted-in account one message naming every place whose bulletin is new or changed, push first and email as the account asks, and logs each decision as a `BulletinAlert` (SNOW-942). Holds 22:00–06:30 Zurich time. Deploys switched off (`schedule_send_bulletin_alerts`) — see [`alerts.md`](alerts.md). |
| Request-log retention | `purge_request_logs --commit` | `30 3 * * *` (daily, 03:30 UTC) | Deletes `RequestLog` rows past the twelve-month retention window the Privacy Policy states (SNOW-775). Runs at :30 on an hour no fetch job uses, because it holds a delete transaction over a table the request path writes to. |
| OAuth token purge | `purge_expired_oauth_tokens --commit` | `45 3 * * *` (daily, 03:45 UTC) | Deletes expired MCP OAuth tokens and authorization codes with django-oauth-toolkit's `clear_expired()` (SNOW-1193). A connected Claude refreshing hourly writes two token rows an hour, and nothing else deletes them. |
| Run-register prune | `prune_command_runs --commit` | `50 3 * * *` (daily, 03:50 UTC) | Marks `CommandRun` rows a killed process left `RUNNING` for over six hours as `INTERRUPTED`, and deletes `SCHEDULER` runs older than 90 days (SNOW-1189). Every other run is kept for good. |
| Suunto workout catch-up | `import_suunto_workouts --commit` | `30 6 * * *` (daily, 06:30 UTC) | Lists the last week of workouts for each connection with "Import new trips" on and enqueues one `import_suunto_workout` task per snow workout the ledger lacks (SNOW-1652). The webhook brings most in within minutes; this sweeps up any notification that was missed. Deploys switched off (`schedule_import_suunto_workouts`) ([why](decisions/suunto-workouts-arrive-by-webhook-with-a-daily-catch-up.md)). |
| what3words fill | `fill_what3words --commit` | `0 4 * * *` (daily, 04:00 UTC) | Converts each `Location` still without a three word address (SNOW-881). Sweeps up rows no mint-time fill covers — a field observation's location, and any row where a conversion failed. A clean no-op when `WHAT3WORDS_API_KEY` is unset, which is what lets it be registered unconditionally. Only enqueues since SNOW-1398, one task per location. Daily because the estate grows with user activity rather than the clock. |
| Slope-sample reconcile | `backfill_route_slope_samples --commit`, then `backfill_trip_slope_samples --commit` | `30 4 * * *` (daily, 04:30 UTC) | The safety net for a terrain-sampling task that was never queued (SNOW-1228). Upload, trip creation and trip edits enqueue sampling after their row has committed, and an enqueue failure there is logged rather than raised — the user's route or trip exists, so a 500 would be a lie — which leaves `slope_samples` null. Both commands select exactly those rows. Deliberately uncapped (SNOW-1243): the commands walk newest-first and leave an unsampleable row (a route outside terrain coverage) eligible, so a `--limit` would let those rows crowd out older ones whose enqueue really failed. Since SNOW-1398 both only enqueue, one task per row, paced on the tile origin's shared slot; a row whose task is still waiting is not enqueued again. The trip pass still runs when the route pass fails, and the first failure is re-raised afterwards. SAC tours are walked by the service instead, in `render_ski_tours` (SNOW-1316). |
| Storm grid fetch | `fetch_storm_grid --commit` | `30 5 * * *` (daily, 05:30 UTC) | Enqueues one task per storm-grid point; each fetches the point's week of hourly forecast in UTC and keeps one `ForecastRecord` per day with the wind at 700 and 250 hPa (SNOW-1641). Paced on the shared `open-meteo` slot and breaker, done before the 06:00 `fetch_weather`. A no-op until `generate_storm_grid --commit` has made the grid. Switch `schedule_fetch_storm_grid`. |
| Storm detection | `detect_storms --commit` | `0 7 * * *` (daily, 07:00 UTC) | Finds the storms one to four days ahead in the morning's storm-grid run, on the whole grid, and records them as `StormCandidate` rows for staff (SNOW-1642); nothing is sent. After the 05:30 grid fetch and the 06:00 `fetch_weather` run whose resort records it counts. Database-only. Exits non-zero when the grid exists but the run has no records. Switch `schedule_detect_storms`. |
| Front detection | `detect_fronts --commit` | `10 7 * * *` (daily, 07:10 UTC) | Finds the warm and cold fronts in the storm grid's latest run, hour by hour, on the whole grid and every forecast day, and records each 6-hour snapshot as a `Front` row, with a `FrontRun` marker for the run, for staff (SNOW-1676); nothing is sent. After the 05:30 grid fetch and the 07:00 `detect_storms`. Database-only. Exits non-zero, writing nothing, when the run has no hours. Switch `schedule_detect_fronts`. |
| Weather page caches | `warm_weather_caches --commit` | `25 * * * *` (hourly, :25) | Fills the weather page's caches for the latest complete run (the story and the encoded bodies of `hours.json`, `wind.json` and `air.json`), so no visitor waits for a build after new grid data, `detect_storms` or a release (SNOW-1711). A run with every cache warm builds nothing. Switch `schedule_warm_weather_caches`. |
| Map feeds | `warm_map_feeds --commit` | `*/5 * * * *` (every five minutes), and straight after each `fetch_bulletins` | Stores the map's ratings, sub-levels, outlines, problem terrain and weather as they are sent, so no visitor waits for a build (SNOW-1787). Every five minutes because `fetch_weather` only enqueues: its stations finish later and out of order. A run with nothing changed builds nothing. Switch `schedule_warm_map_feeds`, which the run after a fetch obeys too. |
| Snow depth | `fetch_snow_depths --commit` | `35 * * * *` (hourly, :35) | Fetches SLF's stations and the snow depth each last measured, and stores one `SnowStation` row each, for the resort page (SNOW-1725), and each Swiss depth station's measured new snow as one `SnowStationDay` per day, pruned after a season (SNOW-1782). Two requests to SLF's public measurement API per network plus IMIS's `daily-snow`: five; about 300 stations and 900 days. A reading with no depth, or an older one, keeps the depth held. Switch `schedule_fetch_snow_depths`. |
| SAC tour render | `render_ski_tours --commit` | `30 5 * * *` (daily, 05:30 UTC) | Enqueues one task per SAC tour the reference-data service has not walked and drawn; each task renders its tour on `SourceSkiTour` and applies it to this host's `SkiTour` (SNOW-1316, SNOW-1345). Idempotent by fingerprint: a normal day finds only the tours a weekly import rewrote. An unanswered tour stores nothing and is tried the next day. |
| Resort-link detector | `link_resort_locations --check` | `0 5 * * *` (daily, 05:00 UTC) | The only scheduled job that writes nothing (SNOW-885). Reports resorts with a coordinate but no pin `Location` (`Resort.location`, SNOW-1144) — each one a resort whose weather is not fetched, still on the map only through the transitional fallback to its mirrored coordinates (removed by SNOW-1147), with nothing else saying so — and exits NON-ZERO when there are any, so the worker log carries the alarm. Since SNOW-1144 every pin writer goes through `set_resort_pin`, so after the one-time backfill this should never fire; if it does, an operator runs `link_resort_locations --commit` by hand. |
| Ingest alarm | `check_ingest` | `50 * * * *` (hourly, at :50 UTC) | Writes nothing (SNOW-1423). Builds the [ingest report](ingest-report.md) for the last day and raises `CommandError` naming each red feed — a provider gone quiet mid-season, places without today's weather, a job that stopped — so Sentry alerts on a feed that fails silently. An off-season bulletin provider is never red. `mcp_runnable`. |
| Social briefing prepare | `prepare_social_briefing --commit` | `5 7 * * *` **Europe/Zurich** (daily, 07:05 Swiss time) | Writes the day's `SocialPost`, `PENDING` with the caption or `SKIPPED` (SNOW-1631). Deploys switched off (`schedule_prepare_social_briefing`). |
| Social briefing publish | `publish_social_briefing --commit` (`--final` at 08:55) | `15,35,55 8 * * *` **Europe/Zurich** | Posts the day's ready, unheld post to Instagram, then the Facebook Page; the 08:55 run fails a post whose images never arrived (SNOW-1631). Deploys switched off (`schedule_publish_social_briefing`). |
| Meta token check | `check_social_token --commit` | `0 9 * * *` **Europe/Zurich** (daily) | Mails admins a week before the Meta Page token expires, or as soon as it is invalid (SNOW-1631). Deploys switched off (`schedule_check_social_token`). |

The three social briefing jobs are the only ones on Swiss wall-clock time, so
they keep their hour across the change to and from summer time; the slides
they post are photographed between them by GitHub Actions
([why](decisions/the-social-briefing-is-photographed-in-ci.md)).

Each job checks a waffle switch, `schedule_<job id>` (for example
`schedule_fetch_bulletins`), when it fires and skips that run while the
switch is off, so a job can be paused from `/admin/waffle/switch/` without a
deploy (SNOW-1201; on production the admin is admin.snowdesk.info, so
`https://admin.snowdesk.info/waffle/switch/`, SNOW-1612). The switches are declared in
`apps/core/fixtures/waffle_switches.json` and created by
`sync_waffle_switches --commit` on every deploy; a new job needs its entry
there, or `tests/test_schedule.py` fails. A job whose switch is missing
runs and logs a warning.

### `purge_request_logs` — enforce the RequestLog retention window

`RequestLog` is written at sign-up, sign-in, subscribe, add-region and
share-click, and every row carries `ip_address`, `city`, `latitude`,
`longitude`, `user_agent` and `session_key`. Until SNOW-775 nothing deleted
any of it, while `/privacy/` told readers technical request data was kept
for fourteen days — a promise no code made true. This command is what makes
the stated period real.

```bash
uv run python manage.py purge_request_logs            # report only
uv run python manage.py purge_request_logs --commit   # delete
uv run python manage.py purge_request_logs --days 90  # try a stricter window
```

**Twelve months, not fourteen days.** The table is not an access log. Rows
exist to give `Account.acquisition_request` its geo and language context
(and gave `Subscription.subscribed_via` the same until SNOW-805 dropped that
model), so a two-week window would blank that for
every account older than a fortnight and defeat the reason the rows are
kept. `RETENTION_DAYS` in the command module is the source of the period —
**the Privacy Policy quotes it, so changing one means changing the other.**

The delete is a hard delete, matching the erasure decision in SNOW-774: an
account deletion removes its rows outright rather than anonymising them, and
a retention sweep that only blanked columns would leave the two paths
disagreeing about what a spent row looks like.

Rows referenced by `Account.acquisition_request` are deleted like any
other — the FK is `SET_NULL`, so the referring row survives with the pointer
cleared. That is
intended: the account keeps its history, the identifiers behind it expire.
`BulletinShareClick.request` is `CASCADE` (SNOW-774), so a click goes with
the request context it consists of; it was `PROTECT`, which would have
aborted the whole nightly run on the first aged click.

Reported counts distinguish request rows from cascaded rows — `delete()`
returns a total that includes both, and reporting that total would overstate
the purge in the one log line an auditor would read.

### `prune_command_runs` — keep the run register honest and small

```bash
python manage.py prune_command_runs            # read-only: what would change
python manage.py prune_command_runs --commit   # persist
```

Two jobs over `CommandRun` (SNOW-1189). A row left `RUNNING` longer than
`--stale-hours` (default 6) belonged to a process that died without
unwinding — a deploy restart, `SIGKILL`, the OOM killer — and is marked
`INTERRUPTED`; a run that really did take longer overwrites the mark with
its real outcome when it finishes. Rows of `SCHEDULER` runs older than
`--days` (default 90) are deleted: `fetch_bulletins` alone writes 48 a day.
Shell, build and `call_command` runs are never deleted — "did this ever run
here?" is the question the register exists to answer. Scheduled daily.

### `purge_expired_oauth_tokens` — delete expired OAuth tokens and codes

Runs django-oauth-toolkit's own `clear_expired()` — expired access tokens,
refresh tokens past their lifetime or revoked, and expired authorization
codes — so the rule for which rows are dead stays with the models that
define them (SNOW-1193, [`docs/oauth.md`](oauth.md)). What it adds is the
command contract: read-only without `--commit`, and the counts deleted
(`access_tokens_deleted`, `refresh_tokens_deleted`, `codes_deleted`) land in
the register — in a dry run too, counted by running `clear_expired()` in a
transaction that is rolled back. Exempt from row streaming: the toolkit deletes in batches of
its own, with no per-row work to count down.

```bash
uv run python manage.py purge_expired_oauth_tokens            # report row counts
uv run python manage.py purge_expired_oauth_tokens --commit   # delete
```

### `mint_mcp_token` — an MCP access token for local testing

mcp-auth's command, not a project one (so it does not follow these rules and
is not registered). Read-only without `--commit`; prints the token once.
Snowdesk usernames are email addresses, and `--resource` must name the
endpoint the token is for (the default is mcp-auth's `/mcp`):

```bash
TOKEN=$(uv run python manage.py mint_mcp_token --username you@example.com \
    --resource http://localhost:8000/api/mcp/ --commit -v 0)
```

### `seed_test_data` — build the navigable test dataset (local dev and CI)

Building the test dataset with the FactoryBoy factories in `tests/factories.py`
is **the default** way to populate a fresh dev/CI database (it replaced the old
`build_test_data` + `loaddata test_data` JSON-fixture path). Running the factories
against a live DB exercises them as a side benefit.

Load the region/resort reference data first, then seed:

```bash
uv run python manage.py loaddata eaws_CH eaws_AT eaws_FR eaws_IT
uv run python manage.py import_resorts --commit
uv run python manage.py seed_test_data --all --commit
```

This brings a freshly migrated DB to a fully navigable state:

- One `Bulletin` + `RegionBulletin` + `RegionDayRating` per
  CH MicroRegion for 2026-04-08 (the map-coverage layer), plus full April 2026
  for CH-4115 (Martigny-Verbier) — 178 of each model.
- All bulletins carry render models at `RENDER_MODEL_VERSION` (day ratings via the
  production `apply_bulletin_day_ratings` service); no rebuild step is needed.
- A small standalone `Location` / `Favourite` set.
- The two named dev accounts (a superuser and an active, CH-4115-subscribed
  normal user that owns the favourites — folded in from the former
  `seed_dev_users` command). Credentials: [`docs/worktrees.md`](worktrees.md).
  `seed_test_data --include user` seeds just the accounts.
- Five `Route`s — an 8-point synthetic skin track above Verbier, parsed from a
  generated GPX by `create_route`, plus the four canonical tracks under
  `apps/routes/fixtures/canonical/` (SNOW-989), through the same upload path —
  and one `Trip` planned off the synthetic one by `create_trip`, all owned by
  the normal dev user. The trip is dated a week ahead of the run so it files
  under "Coming up" and its share link is live — `/trips/` and the map's routes
  panel are otherwise empty until you upload a GPX by hand.

The canonical preview URL after seeding is `/ch-4115/martigny-verbier/2026-04-08/`.

Read-only by default (prints intended counts); `--commit` persists. It refuses to
run when `DEBUG=False` and expects an empty/migrated DB — it creates deterministic
bulletin IDs, so re-seeding a populated DB raises a clean `CommandError`. Exactly one selection flag is required:

- `--all` — seed every model.
- `--include MODEL [MODEL ...]` — seed only the named model(s).
- `--exclude MODEL [MODEL ...]` — seed everything except the named model(s).

Model names are case-insensitive and strongly typed against a `SeedModel`
enumeration (`bulletin`, `regionbulletin`, `regiondayrating`,
`bulletingrouping`, `location`, `favourite`, `user`, `route`, `trip`); an
empty or unknown value
lists the available models. FK prerequisites of a selected model are pulled in
automatically even if not named. The dataset shape (coverage, CAAML template,
danger gradient) lives in module-level helpers in the command; row values come
from the factories.

### `seed_canonical_routes` — give the dev user the canonical routes

SNOW-1023. Reconciles the seeded dev user's (`NORMAL_USER_EMAIL`) copy of
the four canonical tracks in `apps/routes/fixtures/canonical/`:
`seed_test_data` creates them, but it inserts rather than reconciles, so
`bin/init-worktree` runs it only when `db.sqlite3` is first created. This
command runs on every worktree session instead.

For each canonical file the user does not hold (matched on
`source_filename`) it calls `create_route`, the upload path. For each of
the user's canonical routes whose `slope_samples` is null it calls
`build_slope_samples`, with the steepest ground within 40 m (SNOW-1728), as `backfill_route_slope_samples` does; a route the
origin cannot answer for stays null and is not a failure. A route created
in the same run is not sampled a second time. Only canonical routes are
touched.

Read-only by default: the preview lists what would be created and sampled,
and makes no request. When nothing needs doing it prints exactly
`Canonical routes up to date.` (`UP_TO_DATE`), which `bin/init-worktree`
matches to stay quiet. With no dev user it says so and exits 0. Exits
non-zero if a route could not be created or sampling raised. Exempt from
rule 5: the unit of work is the fixed four-file corpus.

```bash
uv run python manage.py seed_canonical_routes            # preview
uv run python manage.py seed_canonical_routes --commit   # apply
```

### `seed_test_week` — load the "golden week" of real bulletins

`seed_test_data` builds a *navigable* dataset from factories, but it is CH-only,
uses one date for the map, and rates every map-coverage region `moderate`. That
makes anything about behaviour **across** days untestable — whether the region
partition shifts between issues, whether a morning bulletin supersedes the
previous evening's, whether a past date is genuinely immutable.

`seed_test_week` loads the **golden week** instead: seven consecutive real days
(Mon 2026-02-09 → Sun 2026-02-15), all three providers, full regional coverage,
selected from the committed archives under `apps/bulletins/local_mirrors/` (SNOW-528).

```bash
uv run python manage.py loaddata eaws_CH eaws_AT eaws_IT eaws_FR
uv run python manage.py import_resorts --commit
uv run python manage.py seed_test_week --commit
```

Nothing is fetched — the full 2025/26 season is already committed and
git-tracked, so the command needs no network access and no running dev server
(unlike `fetch_bulletins --local-mirror`, which replays the same archives over
HTTP and always ends its window at today). Every record goes through the
production `upsert_bulletin`, so the corpus gets its `RegionBulletin` links,
`RegionDayRating` rows and `BulletinGrouping` boundaries from the same services
the live ingest path uses.

Loads roughly 472 bulletins: SLF 144 (morning **and** evening issues on all
seven days), ALBINA 51 (AT + IT), Météo-France 277 (all 35 massifs, from the
BRA archive's XML since SNOW-1539). The week was picked for
structural interest — all five danger levels, and a real mid-week swing
(considerable → high → very_high on the Thursday and Friday → back down).

It is a **separate command**, not a `seed_test_data --include golden-week`
layer: `SeedModel` names *models*, whereas the golden week seeds the same models
from a different *source*, so folding it in would have made
`--include golden-week bulletin` a contradiction and left `--all` carrying a
special-case exclusion to protect the [SNOW-13 query-count
baseline](query-counts.md). Keeping the commands apart makes that baseline safe
structurally.

Read-only by default (a dry run writes nothing at all, not even a
`PipelineRun`); `--commit` persists. It refuses to run when `DEBUG=False`, fails
early with a copy-pasteable `loaddata` line when the region reference data is
missing, and exits non-zero if any record fails to ingest. Re-running is
idempotent — `upsert_bulletin` keys on `bulletinID`.

Week selection and per-provider target-day resolution live in
[`apps/bulletins/services/golden_week.py`](../apps/bulletins/services/golden_week.py); see
[`decisions/golden-week-derived-not-committed.md`](decisions/golden-week-derived-not-committed.md)
for why the corpus is derived at seed time rather than committed as a fixture.

### Region fixtures (operator-loaded, NOT auto-loaded on deploy)

**No deploy loads a fixture.** `build.sh` and `build_headless.sh` both used
to run `loaddata` over the four `apps/regions/fixtures/eaws_*.json` files on
every deploy; that was removed, because `loaddata` writes back every field
its fixture carries and resets every column it does not — silently NULLing
all 461 `MicroRegion.centroid_location` links on each deploy (SNOW-771).
The operator workflow for a fixture change is therefore:

1. Edit the source data (vendored EAWS files, CSV).
2. Rebuild the on-disk fixture (`build_switzerland_fixture --commit`,
   `build_austria_fixture --commit`, `build_italy_fixture --commit`, or
   `build_france_fixture --commit`).
3. Commit and push.
4. Run `load_region_fixtures <CC>… --commit` against the target environment
   (below). It runs `loaddata` and then `link_region_centroid_locations
   --commit` in one go, restoring the centroid links the reload cleared, and
   the ops MCP server's `run_command` can start it, so a release can name it
   as a `Deploy-Step:`. (Resort pins are not fixture data and are untouched;
   `link_resort_locations --commit` is only the one-time SNOW-1144
   backfill.)
   The full sequence is in
   [`runbooks/reset-live-db.md`](runbooks/reset-live-db.md).

`loaddata` is idempotent by primary key and deletes no orphans, so
re-running it is safe — the hazard is the columns it resets, not repetition.

### `load_region_fixtures` — reload region fixtures, then relink centroids

SNOW-1674. Loads `apps/regions/fixtures/eaws_<CC>.json` for each country
named (`CH`, `AT`, `FR`, `IT`; none means all four), then runs
`link_region_centroid_locations --commit`, because `loaddata` resets every
centroid link it touches. A dry run (the default) reads each fixture and
prints its object count per model; `--commit` loads and relinks. Tallies
`fixtures` and `objects`. Exits non-zero when the relink fails.
`mcp_runnable`: four fixtures load in under a minute. Exempt from rule 5:
the unit of work is a fixture file, not a queryset row.

```bash
uv run python manage.py load_region_fixtures                 # preview all four
uv run python manage.py load_region_fixtures AT IT --commit  # reload and relink
```

**Resorts are not a fixture at all.** They are described by one file,
`apps/regions/data/resorts.tsv`, applied by `import_resorts` and written
back by `dump_resorts_sheet` (both below). `Resort` rows are editable data
owned by each environment's database (admin + map editor), so no deploy
touches them. SNOW-817 retired `apps/regions/fixtures/resorts.json`, which
had been a second, partially-overlapping description of the same rows.
Rationale:
[`resorts-are-editable-data`](decisions/resorts-are-editable-data.md).

### `set_example_route` — choose the example route every visitor is offered

SNOW-1230. The map's welcome card ("Explore Snowdesk") and the "?" menu
offer one real tour to explore before a visitor uploads anything. This is
the only writer of it. It takes a canonical track from
`apps/routes/fixtures/canonical/`, makes sure the example owner account
exists (`example-routes@snowdesk.invalid`, unusable password, so the tour
sits in nobody's routes list), imports the track through `create_route`
unless that account already holds it, and marks a share of it as the
example opening on `--date` (`apps.routes.services.example.set_example`).
Replacing an example unmarks the old share onto an ordinary expiry window,
so a copied link keeps working for a while.

Read-only by default: it says what the example is now and what `--commit`
would change, and asks the terrain origin nothing. Prints `Example route up
to date.` when nothing would change. Exits non-zero for a track that is not
canonical or cannot be imported. Exempt from rule 5: one row, no queryset.
Tallies `set` and `routes_created`.

Run it once per environment after deploy; until it has run, the welcome
card simply leaves the example option out.

```bash
uv run python manage.py set_example_route            # preview (Mont Fort – Col de la Chaux, 2026-04-10)
uv run python manage.py set_example_route --commit   # apply
uv run python manage.py set_example_route --track hidden-valley.gpx --date 2026-03-02 --commit
```

### `set_example_trip` — set the sample shared trip the homepage opens

SNOW-1604. The homepage's Trips card opens one shared trip, Backside Mont
Fort, meeting at the Médran lift station in Verbier at 09:00, at the fixed
address `/trips/example/` (`trips:example`). This is the only writer of it
(`apps.trips.services.example.set_example_trip`). It takes the example
route's steps: the example owner account (`example-routes@snowdesk.invalid`,
so the trip sits in nobody's trips list), the canonical
`mont-fort-backside.gpx` imported through `create_route` unless that account
already holds it, a trip on it through `create_trip` unless it already has
one (its meeting point's three words stored, not fetched), and the share,
minted through `mint_trip_share` and marked `Trip.is_example`. Each step is
skipped when already in place. The trip's stored day never shows: its page
always presents it as today's.

Read-only by default: it says what the example trip is now and tallies what
`--commit` would change, `routes_created`, `trips_created` and
`example_set`, each 0 or 1. It writes nothing and asks the terrain origin
nothing. `--commit` tallies the same names. Prints `Example trip up to
date.` when nothing would change. Exits non-zero when the route or the trip
cannot be made. `mcp_runnable`: one route and one trip, done in seconds, so
the ops server can run it as a post-deploy step (`--commit` makes one terrain
lookup). Exempt from rule 5: one row, no queryset.

Run it once per environment after deploy; until it has run, the Trips card
keeps its fallback (My trips signed in, Help signed out).

```bash
uv run python manage.py set_example_trip            # preview
uv run python manage.py set_example_trip --commit   # apply
```

### `compute_basemap_download` — precompute per-region offline tile coverage

Populates `basemap_download` on every `MicroRegion` via
`apps.regions.services.basemap_tiles.build_region_blob`, at the download's
single zoom band (`MICRO_BAND`), clipped to the region's real boundary plus one
margin tile rather than its bounding-box rectangle (SNOW-583).

Region boundaries are static reference data and the basemap tile grid never
changes, so this is a pure function of geometry — there is no incremental or
dirty-tracking state, and a full recompute on every run is safe and idempotent.
`MicroRegion` has no stored `bbox`, so it is derived on the fly from `boundary`;
a region with no `boundary` is skipped and **counted as a failure**, so the
command exits non-zero rather than silently under-covering the map.

**An operator runs it; the deploy does not.** It ran with `--commit` from
`build.sh` until PR #758 took every bulk data write out of that script — 461
rows is not something a deploy should half-apply across three concurrently
deploying services. Run it when seeding an environment
([`reset-live-db`](runbooks/reset-live-db.md)) and after any boundary or
fixture change. The `eaws_CH` fixture already ships `basemap_download` for
Switzerland; this is what backfills the FR/AT/IT fixtures, which don't —
see [`docs/offline-map.md`](offline-map.md).

```bash
# Preview what would change (default — no writes).
uv run python manage.py compute_basemap_download

# Persist the computed blobs (the deploy shape).
uv run python manage.py compute_basemap_download --commit
```

Read-only by default; `--commit` is the only flag. `mcp_runnable` (SNOW-1674):
offline geometry over ~1,500 regions, done in well under a minute, so a
release can name it as a `Deploy-Step:`.

### `export_supported_area` — the 3-D elevation copy's coverage as GeoJSON

SNOW-1444. Writes the supported area to `--output` (default
`supported-area.geojson`): every z12 tile that touches a `MicroRegion.boundary`,
plus a ring of one tile round each, merged into one Polygon or MultiPolygon
(`apps.regions.services.basemap_tiles.supported_area_tiles` and
`tiles_to_geometry`). snowdesk-tiles' `build-dem.sh` clips our copy of
Mapterhorn's elevation tiles to this area. The seasonal refresh that uses it is
in [`self-hosted-tiles`](runbooks/self-hosted-tiles.md#3-d-elevation-demversion).

- Read-only. It writes a file and changes no data, so it has no `--commit`.
- The GeoJSON never goes to stdout, which carries the `iterate_rows`
  countdown and a summary instead (the `--output` case of the stdout
  exemption above).
- By default the area also takes in the **extra outlines** (SNOW-1505): the
  current EAWS `DE-BY` regions, vendored as
  `reference_data/eaws/micro-regions/DE-BY_micro-regions.geojson.json`. They
  cover the Bavarian Alps, where we publish no bulletins but want terrain.
  They get the same z12-plus-ring treatment as a region. `--no-extra` leaves
  them out.
- A region with no boundary is skipped and tallied as `regions_skipped`. If no
  region has a boundary, it writes nothing and exits non-zero, even though the
  extra outlines alone would make an area. That way an empty database cannot
  write a Germany-only file.
- Tallies: `regions_read`, `regions_skipped`, `extra_polygons`, `tiles`.

```bash
uv run python manage.py export_supported_area
uv run python manage.py export_supported_area --no-extra
uv run python manage.py export_supported_area --output /tmp/area.geojson
```

### `import_resorts` — reconcile Resort against the curated sheet

`apps/regions/data/resorts.tsv` is **the** file that describes a resort
(SNOW-817 retired the parallel `resorts.json` fixture). It carries the
editorial columns (operator, website, the `why_it_matters` line, the map
`tier`, elevations, lift/run counts, piste length, season dates, `notes`),
the coordinate pair, and that coordinate's provenance. `import_resorts`
reconciles the database against it in three modes, all on by default, and
a fourth that runs only when named:

| Mode | Effect |
|------|--------|
| `add` | Create a resort for a sheet row whose `uuid` the DB lacks. |
| `update` | Overwrite the editorial fields of rows that do match. |
| `retire` | Retire, re-reason or restore each matching row to its `status` (SNOW-1404). |
| `pins` | Place the pin of a live resort the DB has none for, and move one more than 50 m from the sheet's, through `set_resort_pin` (SNOW-1786). Never in a bare run. |

**Nothing is deleted** (SNOW-1404). `status` is blank for a live resort or
a `Resort.RetiredReason` — `NOT_A_SKI_RESORT`, `DUPLICATE`, `CLOSED`,
`OTHER`; anything else is an error rather than a silent "live". The
`retired_at` and `retired_note` columns sit beside it. A retired resort
leaves every public surface and answers 410 Gone, and the row and its
favourites are kept. A resort the sheet does not list is reported as "not
in sheet" and left alone; a retired sheet row the DB lacks is not created.
`--mode delete` is refused, naming `retire`.

**Creation-time only:** `region`, `canton`, `latitude`/`longitude`, and the
three provenance columns (`geocode_source`, `geocode_confidence`,
`needs_review`). They are read when a row is first created and never
written again, so a resort re-pinned in the map editor cannot be dragged
back to whatever the sheet said. A row carrying a coordinate but no
`geocode_source` is stamped `IMPORT` and `needs_review` — the cautious
default for a coordinate somebody typed in rather than placed on a map.

**`--mode pins` is the deliberate exception** (SNOW-1786). It moves a pin
only when named, and only to a coordinate committed to the sheet after
review, such as SNOW-1786's 31 missing and 8 misplaced Swiss pins. It
writes the pin through `set_resort_pin` (a resort's own `Location` is moved
in place, keeping its weather history), stamps the row's three provenance
columns, and re-keys the resort to the avalanche region its new pin falls
in. It never clears a pin. Run it only on a sheet that mirrors the
target's pins (`dump_resorts_sheet`), or it drags an editor's re-pin back;
its dry run lists every pin it would place or move (`-v2`). Tallies
`pins_set` and `pins_moved`.
A row that would need creating without a `region` is reported as an error
rather than guessed at. The `canton` follows the region's country
(`validate_canton`, SNOW-1509): a Swiss region needs one, and a region in
Austria, Italy or France takes none — a blank canton imports there, and a
canton given for one is an error.

Read-only by default; the dry-run at `--verbosity 2` prints a field-level
diff. Validation failures (a bad season date, a non-numeric elevation, an
unknown region) abort the whole run — nothing is half-applied.

```bash
uv run python manage.py import_resorts                     # preview everything
uv run python manage.py import_resorts -v2                 # field-level diff
uv run python manage.py import_resorts --commit            # apply
uv run python manage.py import_resorts --mode update --commit   # fields only
uv run python manage.py import_resorts --file /path/to.tsv      # other export
```

After editing resorts locally, write them back with
`dump_resorts_sheet --commit` so fresh worktrees and CI start from the same
data. Against staging/production, run the import by hand — it is not part
of any deploy.

### `import_locations` — reconcile the curated location estate

Locations are curated data on exactly the `import_resorts` conventions:
uuid-keyed, `--mode add/update/delete`, read-only unless `--commit`. It
reads **two** sheets, both under `apps/locations/data/`:

| File | One row per | Keyed by |
|---|---|---|
| `locations.tsv` | a place | `uuid` |
| `resort_locations.tsv` | a resort-to-location link | `(resort_uuid, location_uuid)` |

Two sheets rather than extra columns on the resort sheet, because
flattening would cap how many locations a resort can have and force Mont
Fort to be repeated once per resort — the duplication `Location` exists to
remove. One command applies both in one transaction: a link is meaningless
without its location, and a half-applied run would leave links dangling.

**`delete` is scoped to the curated estate** — the sweep runs over
`Location.objects.named()` only. Anonymous rows minted from favourites and
observations are not the sheet's to own, and deleting them would destroy
user data.

**There is no elevation column.** Elevation is always derived
([`docs/locations.md`](locations.md)); `fill_location_elevations` (below)
resolves it via `fetch_elevation`. An import does not trigger it; a save in
the editor or the admin does (SNOW-1226), so after an import run the
command by hand. That makes it a **check on the curation**: compare a resolved
height against the resort sheet's `base_elevation_m` / `top_elevation_m`
before committing, because a location whose height is nowhere near the
expected figure has been mis-pinned.

Like `import_resorts`, deliberately **not** wired into `build.sh` — these
rows are editable data owned by each environment's database.

```bash
uv run python manage.py import_locations                    # preview everything
uv run python manage.py import_locations -v2                # row-level diff
uv run python manage.py import_locations --commit           # apply
uv run python manage.py import_locations --mode update --commit  # fields only
```

### `dump_locations_sheets` — write the location estate back to its sheets

The other half of `import_locations`, and what makes an edit durable. The
in-map location editor (`/map/?edit=locations` — SNOW-755) and any hand edit
write to **this environment's database only**; until the sheets under
`apps/locations/data/` carry the change, the next `import_locations`
reconciliation would delete it. This command renders both sheets from the
current rows, prints a per-file `+added/-removed` summary, and writes only
under `--commit`.

Three things about the emitted shape matter:

- **`note` is carried forward, not derived.** It is a sheet column with no
  database column behind it — a curator's working note, which
  `import_locations` reads and discards. The dump reads the notes off the
  sheet already on disk, keyed by uuid, and writes them back. A location
  the sheet has never seen gets an empty note.
- **`elevation_m` is never written**, for the reason `import_locations`
  never reads one: it is derived.
- **Only `named()` locations are dumped** — the same boundary
  `import_locations`'s `delete` mode respects.

Rows are ordered by uuid (links by the location's, then the resort's), so
two consecutive runs produce identical files and a `git diff` shows only
what actually changed. The round trip is the property to check after a
curation session: `dump_locations_sheets --commit`, then
`import_locations` must report **no changes**.

```bash
uv run python manage.py dump_locations_sheets            # preview diff only
uv run python manage.py dump_locations_sheets --commit   # write both sheets
uv run python manage.py dump_locations_sheets --commit \
    --file /tmp/locations.tsv --links-file /tmp/resort_locations.tsv
```

### `build_place_candidates` — build the place-candidate file from OSM and GeoNames

SNOW-1609 ([why](decisions/place-candidates-are-a-committed-file-reviewed-in-batches.md)).
Offline: it queries Overpass by each `SubRegion`'s bounding box (tiled
above 1°) for the countries asked for, keeps the settlements that lie in one
of their `MicroRegion` rows, downloads the GeoNames dump for each country
and writes `apps/locations/data/place_candidates.tsv`, one row per
candidate: a town or village within 2 km of a lift or ski area, or a hamlet
within 500 m of a station, with its alternate names and nearest station
within 10 km. The rules are in `apps/locations/services/place_candidates.py`.

- **No arguments** builds CH, FR, AT and IT and reports; `--country` (repeatable)
  narrows it. Writes only with `--commit`; `--output` writes elsewhere.
- **Offline**: `--osm-file` (an Overpass JSON answer) and `--geonames-file`
  (a `.zip` as downloaded, or the `.txt`), both repeatable, replace the
  network. `--delay` paces Overpass (5 s).
- Not `mcp_runnable`: it calls two outside hosts for minutes and its
  product is a file to commit. A failed request exits non-zero.

```bash
uv run python manage.py build_place_candidates --country CH            # report only
uv run python manage.py build_place_candidates --country CH --commit   # write the file
```

### `import_place_candidates` — load the place-candidate file into the review queue

SNOW-1609. Upserts one `PlaceCandidate` per row of
`apps/locations/data/place_candidates.tsv`, keyed by `osm_id`, each in the
region `regions_for_points` places it in and scored against every live
resort. Staff then review the queue with the ops tools
(`next_place_candidates`, `review_place_candidates`; see
[mcp-server.md](mcp-server.md#place-tools)).

- **A new row** is pending, or matched (left out) at 90+. **A pending or
  matched one** takes the file's values and is scored again. **A dropped
  one** stays dropped. **An approved one** keeps its status; its place takes
  the new point (through `Location.move_to`) and alternate names and keeps
  its name. A pending candidate the file no longer lists is scored again,
  streamed with `iterate_rows`.
- **A point in no region** is skipped and counted (`skipped_no_region`).
- Read-only unless `--commit`: the run is made in one transaction and rolled
  back, so a dry run counts exactly what a commit would do. Tallies
  `created`, `updated`, `unchanged`, `kept_dropped`, `approved_updated`,
  `approved_unchanged`, `skipped_no_region` and `rescored`.
- `mcp_runnable`, and not on `enqueue_each`: about 1,000 rows from a
  committed file, no outside call, one transaction.

```bash
uv run python manage.py import_place_candidates            # preview
uv run python manage.py import_place_candidates --commit   # apply
```

### `fetch_weather` — today's Open-Meteo forecast for every active location

Rebuilt by SNOW-759. It fetches the curated estate,
`Location.objects.active()`: a location reachable from a `ResortLocation`, a
resort's pin or a `MicroRegion.centroid_location`. Since SNOW-1265 that is
all it fetches. A favourite, a trip's meeting point and a route's start
borrow the nearest curated forecast instead.

**Through the weather service since SNOW-1253.** With `--commit` the curated
estate is first mirrored into ingest's station list (`SourceLocation`, under
each location's own uuid, which becomes its `source_uuid`). Each station is
then fetched into `SourceWeather`, and each row is applied into `Weather`
through `upsert_weather`, the same apply a pull from
`/api/data/v2/weather/` runs. Since SNOW-1399 the fetch is one
`fetch_station_task` per station (`apps/weather/services/station_tasks.py`),
enqueued through `enqueue_each` and paced by `--delay` (half a second by
default, the gap each waits for on the shared `open-meteo` slot); a 429
or an outage (timeout, refused connection, 5xx) opens the `open-meteo`
breaker for five minutes, while a 4xx fails its station alone. A task reads today when it
runs. A read-only run mirrors nothing, asks nothing and writes nothing: it
counts. The register tallies
`stations_created`, `stations_updated`, `stations_deleted` and
`stations_linked` beside `enqueued`, `already_queued` and `failed`.

**It also prunes old forecast records** (SNOW-1640). Each run's
`ForecastRecord` rows are kept 365 days from their run. `--commit` deletes
the expired ones across every location, including one no longer fetched,
and a read-only run counts them. Tallied as `forecast_records_pruned`.

**An observation-only location is excluded.** A field report must not mint a
billable forecast call, and must never raise a forecast panel on a public
surface. The boundary is `LocationQuerySet.active()`, asserted in
`tests/locations/test_models.py`.

The two passes this replaces (a region pass over `MicroRegion.centre` and a
point pass over a quantised `ForecastCell` grid) resolved to the same places
by two routes, so `--skip-points` is gone with the second pass and
`--add-history` with the history table — the `Weather.forecast` column now
does that job inside the row.

**Historical days are not this command's business.** A day is written once,
on the day it is current, and `upsert_weather` then refuses to rewrite it.
Filling a day this command missed is `backfill_weather` (below), a different
job against a different upstream.

Streams the estate through `iterate_rows`, so stdout reads as a countdown.
A failed task never aborts the batch; where tasks run inline it makes the
command exit non-zero, and in production it shows on the task result.

Before its first useful run in an environment, every micro-region needs a
centroid `Location` — see
[`runbooks/region-centroid-backfill.md`](runbooks/region-centroid-backfill.md),
which also carries the Open-Meteo cost this command's cadence implies.

```bash
uv run python manage.py fetch_weather           # preview (counts)
uv run python manage.py fetch_weather --commit  # mirror and enqueue
```

### `forecast_history` — how a storm built up in the forecast

SNOW-1640. For each forecast day (today and the six after it, or `--day`),
prints for each lead day from six out to the day itself how many ski
resorts the forecast then had at or above `--threshold` cm (default 20), in
`--country` (default CH): `N of M resorts`. Each resort is counted once, at
its Mid, else the resort itself (its Base link, else its pin) —
`resort_count_points`. M is the resorts with a fetched point; one with a
point but no record at a lead is shown as "without a forecast" and left out
of N; resorts with no point are counted once in the footer. Reads
`ForecastRecord`, which `fetch_station_task` writes on every live fetch.

Read-only, `mcp_runnable`, tallies `days` and `resorts`. No row loop: it
aggregates one query of records into counts (exempt from `iterate_rows`).

```bash
uv run python manage.py forecast_history
uv run python manage.py forecast_history --day 2026-12-11 --threshold 30 --country AT
```

### `generate_storm_grid` — choose the storm grid's mountain points

SNOW-1641. Cuts the box 43.5–48.5 N, 5–16.5 E into 10 km squares from a
fixed corner (43.5 N, 5 E; each row's longitude spacing taken at its centre
latitude), samples each square at a fixed 3×3 lattice rounded to 4 dp, and
looks the samples' heights up on Open-Meteo's elevation endpoint a hundred
to a request, each request after its turn on the `open-meteo` slot. A
square keeps the sample nearest the band's midpoint among those inside the
band, 2,000–2,500 m by default (`--min-elevation`, `--max-elevation`); a
square with none gives no point. Each point's country is its avalanche
region's, blank outside every region.

Dry run by default: it walks every square inline and still asks for the
heights, which is how it counts, but writes nothing. Tallies `cells` and
`points_found`. A 429 or an outage opens the `open-meteo` breaker and fails
the run.

`--commit` only enqueues (rule 7): one `generate_grid_row_task`
(`apps/weather/services/grid_tasks.py`) per latitude row of squares, 56
in all, through `enqueue_each`, staggered by the widest row's requests on
the `open-meteo` slot. It asks nothing itself and tallies `cells`
(computed), `enqueued`, `already_queued` and `failed`. Each task looks its
row's samples up a hundred to a request, chooses and resolves its points
(`apps/weather/services/storm_grid.py`) and upserts them in one
transaction: an unchanged point is left alone, so a second run writes
nothing, and a point a narrower band no longer chooses is not deleted. A
429 or an outage opens the breaker, fails that row's task with nothing of
the row written, and every later row task returns at once; run the
command again to fill the rows left.

`mcp_runnable`: on production `run_command` with `commit: true` enqueues
the rows and returns in seconds (the dry run walks the grid's ~450 paced
requests on the worker, a couple of minutes). Staging's `run_command`
refuses, because its tasks run inline, so staging runs it from a shell.
See [why the grid is not a Location](decisions/the-storm-grid-is-not-a-location.md).

```bash
uv run python manage.py generate_storm_grid               # count the points
uv run python manage.py generate_storm_grid --min-elevation 1800 --max-elevation 2400
uv run python manage.py generate_storm_grid --commit      # enqueue a task per row
```

### `fetch_snow_depths` — SLF's stations, their snow depth and daily history

Fetches SLF's automatic stations and study plots, with the latest depth
each measured, and stores one `SnowStation` row per station (SNOW-1725).
Since SNOW-1782 it also keeps a daily history: one `SnowStationDay` per
Swiss depth station per day, the measured new snow and depth, from IMIS's
`daily-snow` series and the study plots' morning readings (stored as the
day before). Today and yesterday (Europe/Zurich) are refined in place; an
older day is created if missing and frozen once held. An hourly run is five
requests. `--days 7` (choices 3 and 7, default 3) asks `daily-snow` for a
week and pulls each Swiss study plot's last seven mornings, one request
each (about 85): the first-run backfill, as SLF keeps no more than a week.
`--commit` also prunes days older than a season. Without `--commit` it
fetches and prints how many stations and days it would create, update and
leave, how many days it would skip and prune. Tallies `stations`,
`created`, `updated`, `unchanged`, `days_created`, `days_updated`,
`days_unchanged`, `days_skipped`, `days_pruned` and `failed`; a fetch that
fails exits non-zero and writes nothing. `mcp_runnable`. Hourly at :35
(`schedule_fetch_snow_depths`).

```bash
uv run python manage.py fetch_snow_depths            # preview
uv run python manage.py fetch_snow_depths --commit
uv run python manage.py fetch_snow_depths --days 7 --commit   # first run
```

### `link_snow_station_locations` — SLF's stations as weather points

Makes every Swiss SLF station that measures snow on the ground, and has
reported in the last 14 days, a weather point (SNOW-1726): a curated,
unretired resort's point within 1 km and 100 m takes the station, and any
other station gets a named point of its own, which it owns
(`owns_location`); only an owned point is ever moved or renamed. A station
that no longer qualifies keeps its own point, inactive (`location_active`),
or lets a shared resort point go. Without `--commit` it prints how many stations would be created,
linked, relinked, unlinked, moved and left unchanged; with it, the links
are written in one transaction and each changed station's id and label is
printed. Tallies those six outcomes, zeros included, and `failed` on an
error, which exits non-zero. Matched as a whole, nearest pair first, so it
does not stream rows. `mcp_runnable`. Run after `fetch_snow_depths` and
after a resort point is added or moved
([why](decisions/slf-stations-are-swiss-weather-points.md)).

```bash
uv run python manage.py link_snow_station_locations            # preview
uv run python manage.py link_snow_station_locations --commit
```

### `fetch_storm_grid` — the storm grid's daily forecast

SNOW-1641. With `--commit`, enqueues one `fetch_grid_point_task` per
`GridPoint` through `enqueue_each`. Each task fetches the point's next
seven days of hourly forecast in UTC (`fetch_grid_forecast`, model
`GRID_FORECAST_MODEL`) and writes, in one transaction, one
`ForecastRecord` per UTC day: the resort history's six figures plus the
strongest wind and its main direction at 700 hPa (about 3,000 m) and
250 hPa (about 9,000 m). A second run the same day refines the same
records. No `Weather`, `SourceLocation` or `SourceWeather` row is written.
Paced by `--delay` (default 0.5 s) on the shared `open-meteo` slot; a 429
or an outage opens the breaker and the rest of the grid waits for the next
run. Exits non-zero when a task run inline failed.

Read-only by default (counts). `mcp_runnable`: it only enqueues. Scheduled
daily at 05:30 UTC (`schedule_fetch_storm_grid`). Its records are pruned
with the rest by `fetch_weather --commit`, a year after their run; the
grid's backfilled history (`backfill_forecast_history`) is kept.

```bash
uv run python manage.py fetch_storm_grid           # preview (counts)
uv run python manage.py fetch_storm_grid --commit  # enqueue one fetch per point
```

### `detect_storms` — find the storms in the grid's forecast

SNOW-1642, SNOW-1694. Reads one run of the storm grid's forecast (live
`ForecastRecord` rows of every grid point, leads 0–4; `--day`, default
today's UTC run) and finds, on the whole grid, the windows of consecutive
days one to four days ahead on which at least one connected area of
`--area-points` neighbouring grid points gets `--point-threshold` cm or
more. A storm across a border is one window listing every country it
covers. Each is labelled from its steering wind (Nordstau, Südstau,
Westlage, other), counted as "N of M resorts" across every grid country at
`--threshold` cm on a day of it, the way `forecast_history` counts, named
with its resorts' avalanche regions, and linked to the day before's
overlapping candidate. The flags default to the `STORM_AREA_POINTS`,
`STORM_POINT_SNOW_CM` and `STORM_RESORT_SNOW_CM` settings; `--area-points`
is a positive integer. Rules and why:
[storm candidates](decisions/storm-candidates-are-detected-on-the-grid-and-linked-through-resorts.md),
[connected areas](decisions/storms-are-connected-areas-on-the-grid.md).

`--last-runs N` detects the N runs ending with `--day`, oldest first, since
each run links to the run before's candidates; SNOW-1694's deploy step,
`detect_storms --last-runs 7 --commit`, rebuilds the last week with it.
Re-running it changes nothing.

Read-only by default: prints each window and what it would write and
remove. `--commit` reconciles the run's candidates in one transaction,
removing the ones a refined forecast no longer has. Tallies `candidates`,
`confirmed` and `removed`, summed over the runs. Exits non-zero when the
grid exists but a run asked for has no records (the fetch has not landed),
naming each such run. `-v 2` lists
each window's regions. `mcp_runnable`; no row loop: one aggregated pass
(exempt from `iterate_rows`). Scheduled daily at 07:00 UTC
(`schedule_detect_storms`). Staging does not run it: it copies production's
candidates through `pull_reference_data` (SNOW-1657).

```bash
uv run python manage.py detect_storms                        # today's run, read-only
uv run python manage.py detect_storms --commit               # record it
uv run python manage.py detect_storms --day 2026-12-08 --country AT --threshold 30
```

### `detect_fronts` — find the fronts in the grid's latest run

SNOW-1676. Reads one run of the storm grid's hours (the `GridHourly` rows
of that run only; `--day`, default the newest run any point holds) and
finds, on the whole grid and every day of the forecast, the warm and cold
fronts in each `FRONT_STEP_HOURS` snapshot: the grid points whose 850 hPa
temperature, smoothed `FRONT_SMOOTHING` times over their neighbours,
changes by `--delta` °C or more, kept to the leading edge the 700 hPa wind
moves them towards, in connected areas of `--area-points` or more. The
flags default to the `FRONT_DELTA_C` and `FRONT_AREA_POINTS` settings;
`--area-points` is a positive integer. Occluded fronts are off
(`FRONT_OCCLUDED_ENABLED`). Rules and why:
[fronts](decisions/fronts-are-stored-snapshots-of-the-latest-grid-run.md).

Read-only by default: prints each front and what it would write and
remove. `--commit` writes the run's fronts and its `FrontRun` marker (a
run with no front included) and removes the fronts a refined run no
longer has, in one transaction. Tallies `warm`, `cold`, `occluded` and
`removed`. A run with no hours raises `RunMissing`: the command exits
non-zero and writes nothing, so the stored fronts stay. A past run cannot
be rebuilt: `GridHourly` keeps only the latest run. `-v 2` lists each
front's points. `mcp_runnable`; no row loop: one aggregated pass (exempt
from `iterate_rows`). Scheduled daily at 07:10 UTC
(`schedule_detect_fronts`). Staging does not run it: it copies
production's fronts through `pull_reference_data`.

```bash
uv run python manage.py detect_fronts                              # latest run, read-only
uv run python manage.py detect_fronts --commit                     # record it
uv run python manage.py detect_fronts --day 2026-12-18 --delta 2.0 --area-points 6
```

### `warm_weather_caches` — fill the weather page's caches

SNOW-1711. The weather page's story and the encoded, gzipped bodies of
`hours.json`, `wind.json` and `air.json` (`apps/core/json_body.py`) are
cached on the latest complete run's data, so new grid data, a
`detect_storms` run or a release that bumps a cache version empties them.
Until this command the first visitor after that waited for the build. It
checks each cache's key for the latest complete run (`story_cache_key`,
`hours.cache_key` and the like): read-only, it prints each cache as
`cached` or `would build`; `--commit` builds the missing ones. A JSON
cache for a run too few points hold the hours of is `skipped` (its
endpoint answers 404). Tallies `cached`, `to_build`, `built` and
`skipped`. No complete run: nothing to do, zeros. `mcp_runnable`; no row
loop (four builds, exempt from `iterate_rows`). Scheduled hourly at :25
(`schedule_warm_weather_caches`); the scheduler shares the web service's
`DatabaseCache`, so its builds serve the page.

```bash
uv run python manage.py warm_weather_caches            # which caches are cold, read-only
uv run python manage.py warm_weather_caches --commit   # fill them
```

### `warm_map_feeds` — store the map's feeds ready to send

SNOW-1787. Five of the map's feeds (`/api/ratings/`,
`/api/rating-subdivisions/`, `/api/bulletin-groupings.geojson`,
`/api/problem-terrain/`, `/api/weather.geojson`) are `FeedBody` rows holding
gzipped JSON ([why](decisions/map-feeds-are-stored-encoded.md)). This command
builds each row that is missing or whose source tables have changed: the
whole-season ratings for the four countries, every day of the map's date
track, and today's and tomorrow's weather. Each answer ends in one state,
tallied: `unchanged`, `settled` (a day no scheduled ingest can change, not
compared), `to_build` (read-only), `built`, `failed`, `to_delete`
(read-only) and `deleted` (a past day's weather). `--commit` also prints each answer it builds. A failed answer is
logged, the others are still built, and the command exits non-zero.
`mcp_runnable`; no row loop.

**After rewriting settled days, run it with `--from`.** A settled day whose
ratings are written again is found by the next scheduled run, which covers
`fetch_bulletins --force`, a backfill, `recompute_day_ratings` and
`rebuild_render_models`. What writes no rating is not found:
`round_grouping_boundaries`, and ratings or outlines deleted by hand.
`--from <first changed day> --commit` compares those days at once; use it
after the others too when the map should not wait. Let the tasks those
commands enqueue finish first.

```bash
uv run python manage.py warm_map_feeds                             # what is out of date, read-only
uv run python manage.py warm_map_feeds --commit                    # build it
uv run python manage.py warm_map_feeds --from 2026-11-01 --commit  # settled days as well
```

### `send_bulletin_alerts` — tell each person what changed in their places

SNOW-942. Walks `Account.objects.alerting()` with `iterate_rows` and, for
each account, decides every pinned region and saved resort against its own
`BulletinAlert` log, builds one message and delivers it. Read-only without
`--commit`: it prints what each account would get and writes no row.
`--ignore-night-hold` runs inside 22:00–06:30 (for testing). Gated since
SNOW-1491: only the accounts something changed for since the last
committed run that evaluated are walked, and with none the run is skipped;
`--full` walks every alerting account. Outside the night hold, `--commit`
also enqueues every retired-device email still owed (SNOW-1494, tallied
`retired_notices_enqueued`, zero on a dry run) and requests weather at
the own points of every listed resort someone gets alerts for (SNOW-1638,
tallied `resort_points_requested`, counted on a dry run). Since SNOW-1575 the same
run sends powder alerts (new snow about to fall at a saved place), joined
to the account's one message. Tallies `held` (1 inside the night hold),
`gated` (1 when skipped), `resort_points_requested`, `accounts`, `messages`, `powder_messages` (the
messages carrying snow), `pushes`, `emails`, `failed`; any failure exits
non-zero. Rules:
[`alerts.md`](alerts.md).

```bash
uv run python manage.py send_bulletin_alerts                  # preview
uv run python manage.py send_bulletin_alerts --commit         # send and log
uv run python manage.py send_bulletin_alerts --commit --full  # everyone
```

### `resend_bulletin_alert` — send someone's last alert again

SNOW-1493. Resends one account's newest delivered message exactly as it
went: the stored `title`, `body` and `url`, nothing recomposed. Never writes
the send log, so the hourly run is unaffected. With no arguments it does
nothing but print its usage: a default listing would put who was sent what
in the command register (the rule 1 exemption). `--email` alone
shows the last alert and the channels a resend would use (`would_push`,
`would_email`). `--commit` sends: by the account's own settings, or by
`--channel push|email|both`, which overrides `alert_email` but never emails
an unverified address. FALLBACK emails unless a confirmed device took the
push, and each push is counted towards retiring a device that never
confirms (SNOW-1494). Tallies `pushed`, `push_failed`, `emailed` and
`email_failed`, and exits non-zero when a commit reached no channel.
`mcp_runnable`.

```bash
uv run python manage.py resend_bulletin_alert                          # usage only
uv run python manage.py resend_bulletin_alert --email a@example.com    # preview
uv run python manage.py resend_bulletin_alert --email a@example.com --commit
```

### `replay_bulletin_alerts` — read a season of alerts before anyone gets one

SNOW-949. Replays a provider's committed archive for one region and prints
every alert a subscriber would have received, in delivery order. Reads the
archive file only; there is nothing to commit. Stdout is the data artefact
(the countdown exemption). Tallies `sent` and `skipped`. The staff page
`/_alerts-replay/` renders the same schedule.

```bash
uv run python manage.py replay_bulletin_alerts                     # CH-4115, SLF
uv run python manage.py replay_bulletin_alerts --mode CHANGES --all
```

### `prepare_social_briefing` — choose the day's resort and write its post

SNOW-1631. Picks the day's resort from `ROTATION` (`apps/social/rotation.py`,
cycling by the day's ordinal and passing any resort whose region has no
`RegionDayRating` with a `source_bulletin` that day), builds the caption with
`build_caption(build_briefing(resort, day))` and writes the day's
`SocialPost` `PENDING`, or `SKIPPED` when no resort qualifies. A day that
already has a row is left alone. Dry by default: it prints the pick (and,
at `-v 2`, the caption). Exits non-zero, naming them, when `META_PAGE_ID`,
`META_IG_USER_ID` or `META_PAGE_TOKEN` is empty. One row per day, so it does
not stream with `iterate_rows`. Tallies `prepared`, `skipped`, `existing`.
`mcp_runnable`.

```bash
uv run python manage.py prepare_social_briefing                       # preview today
uv run python manage.py prepare_social_briefing --commit              # write today's post
uv run python manage.py prepare_social_briefing --date 2026-12-07 -v 2
```

### `publish_social_briefing` — post the day's briefing to Instagram and Facebook

SNOW-1631. Claims the day's `READY`, unheld `SocialPost` (one transaction,
`select_for_update` and a conditional update to `PUBLISHING`) and posts it
through the Graph API: Instagram first as a five-slide carousel, then the
Facebook Page as a five-photo post, saving each Meta id as it comes back so a
retry never posts Instagram twice. A held row is left alone; a `PENDING` row
waits, and with `--final` (the 08:55 run) becomes `FAILED` at `DEADLINE`
and admins are mailed once. An Instagram failure is `FAILED`; a Facebook
failure after Instagram went live is `PARTIAL`, which staff retry from
`/_social/`. Dry by default: it says what it would do and calls nothing.
Exits non-zero on a failed or partial post, and when the Meta settings are
empty. Tallies `published`, `partial`, `failed`, `held`, `waiting`,
`deadline`. `mcp_runnable`.

```bash
uv run python manage.py publish_social_briefing                     # preview
uv run python manage.py publish_social_briefing --commit            # post
uv run python manage.py publish_social_briefing --commit --final    # the 08:55 run
```

### `check_social_token` — warn before the Meta token stops working

SNOW-1631. Asks Meta's `debug_token` about `META_PAGE_TOKEN`: it never
expires (`expires_at` 0), it is valid until a date, it expires within seven
days, or it is invalid. With `--commit` the last two are mailed to `ADMINS`;
without it nothing is sent. An invalid token, an empty one or an
unreachable Meta exits non-zero. Writes nothing. Tallies `valid`,
`expiring`, `invalid`, `emails`. `mcp_runnable`.

```bash
uv run python manage.py check_social_token            # report
uv run python manage.py check_social_token --commit   # report and mail admins
```

### `mirror_reference_data` — copy the curated estate into the service

SNOW-1271. Until the reference-data service has its own editor, production
is where the estate is curated: the resort sheet and `import_resorts`, the
location sheets, and the staff map-admin overlays all write production's
own `Location`, `Pass` and `Resort`. This command copies them into the
service's tables, which `/api/data/v2/{locations,passes,resorts}/` serve:

1. **Places**, through the same `mirror_reference_locations` that
   `fetch_weather` runs: every public `Location` becomes a `SourceLocation`
   under its own uuid, with a `document` of its kind, short id, what3words
   address and the regions it is the centre of.
2. **Passes**: every `Pass` becomes a `SourcePass`, `{"name", "website"}`.
3. **Resorts**: every slugged `Resort` becomes a `SourceResort` whose
   document is the v1 resort item with every relation named by the
   service's uuid: the region by code, the pin and roles by
   `Location.source_uuid`, the passes by `Pass.source_uuid`.

A row with no `source_uuid` is given its own uuid first. A row that is gone
is tombstoned (`deleted_at`), never deleted, and a document is rewritten
only when its hash changes, so `updated_at` reads as "changed since".

Read-only by default: the mirror runs inside a transaction that is rolled
back, so the preview's counts are exactly what a commit would do. It
tallies `<kind>_<outcome>` for `locations`, `passes` and `resorts` and each
of `created`, `updated`, `deleted`, `unchanged` and `linked`. Exempt from
the row countdown: each step reconciles a whole list, not a row at a time.

```bash
uv run python manage.py mirror_reference_data           # preview
uv run python manage.py mirror_reference_data --commit  # write
```

### `import_ski_tours` — swisstopo's ski-touring map into the service

SNOW-1276. swisstopo publishes its ski-touring map (STAC collection
`ch.swisstopo-karto.skitouren`, OGD licence, "© swisstopo") as a zip of two
GeoPackages in LV95. This command reads the STAC item for the zip's URL,
downloads it (about 17 MB) and:

1. makes the service's `SourceSkiSegment` rows equal `ski_network_2056`
   (about 20,000 segments, keyed by a uuid5 of `segm_id`) and its
   `SourceSkiTour` rows equal the named SAC tours in `ski_routes_2056`
   (about 2,900, keyed by swisstopo's `route_uuid`; the layer's 7,800
   lines with no route information are skipped). Lines are simplified to
   5 m and held as WGS84 GeoJSON. Unchanged rows are not rewritten, and a
   line swisstopo dropped is tombstoned;
2. applies what changed to this instance's `SkiSegment` and `SkiTour`
   (`apps/routes/services/ski_network.py`), the same apply
   `pull_reference_data` runs elsewhere.

Read-only by default: both steps run inside a transaction that is rolled
back. Tallies `service_<kind>_<outcome>` for the sync (`created`,
`updated`, `deleted`, `unchanged`, `failed`) and `<kind>_<outcome>` for the
apply, kinds `ski-network` and `ski-tours`. A row the import cannot read
(SNOW-1489) is logged at ERROR, counted `service_<kind>_failed` and keeps
its stored copy rather than being tombstoned; a tour whose `route_uuid`
cannot be read holds back that layer's tombstones for the run. An
unreadable row, like an item this instance cannot apply, makes the command
exit non-zero; with `--commit` the readable rows are written first. Exempt
from the row countdown: each step reconciles a whole layer. `--archive PATH` reads a
local zip instead of downloading, for an instance with no outbound access.
A first import takes about 20 seconds; an unchanged one about 9. `mcp_runnable` since SNOW-1400: one download and one transaction per
layer, so it finishes well inside the task worker's minutes, and it stays
a single transaction because a half-applied layer would tombstone live
rows.

```bash
uv run python manage.py import_ski_tours                 # preview
uv run python manage.py import_ski_tours --commit        # write
uv run python manage.py import_ski_tours --archive skitouren_2056.gpkg.zip --commit
```

### `import_rest_zones` — FOEN's wildlife rest zones into the service

SNOW-1263. FOEN publishes the wildlife rest zones (layer
`ch.bafu.wrz-wildruhezonen_portal`, OGD licence, "© BAFU") through the
geo.admin REST API. This command asks `find` for each of the 26 cantons
(`GEO_ADMIN_API_URL`), about 1,000 zones in all, and:

1. makes the service's `SourceRestZone` rows equal them, keyed by a uuid5
   of the zone's geo.admin feature id. Each document holds the name, the
   binding status, the restriction and its period, the canton, the
   canton's page for the zone (or null) and the polygon in WGS84. Unchanged
   rows are not rewritten, and a zone FOEN dropped is tombstoned;
2. applies what changed to this instance's `RestZone`, through the same
   apply as the ski-touring lines.

**All or nothing:** if any canton's request fails, or a feature has no id
or polygon, nothing is written and the command exits non-zero — a partial
fetch would otherwise tombstone every zone in the missing cantons
([why](decisions/rest-zones-are-imported-whole.md)). Read-only by default:
both steps run inside a transaction that is rolled back. Tallies
`service_rest-zones_<outcome>` and `rest-zones_<outcome>`. Exempt from the
row countdown: each step reconciles the whole layer.

```bash
uv run python manage.py import_rest_zones            # preview
uv run python manage.py import_rest_zones --commit   # write
```

### `backfill_weather` — sweep up the missing days, newest fortnight first

The complement of `fetch_weather` (SNOW-731). Walks the same
`Location.objects.active()` estate and fills days between
`settings.WEATHER_BACKFILL_FLOOR` and **yesterday** that have no `Weather`
row, against the Open-Meteo historical forecast API
(`settings.OPEN_METEO_HISTORY_BASE_URL`). **Scheduled hourly at :20**
(SNOW-1245); each run is one budgeted sweep, and the runs together sweep
up everything missing over time.

**Through the weather service since SNOW-1275.** The sweep walks the
selected locations' stations (`SourceLocation`, matched on `source_uuid`),
diffs and writes `SourceWeather`, and applies each written row into
`Weather` as `fetch_weather` does. A past day `Weather` already holds is
kept. A day the service already holds but `Weather` lacks — its apply
failed once, or it was written before the place was mirrored here — is
copied across first (`replay_held`, tallied `replayed`) with no upstream
call, since the service's diff would never select it again. The service
therefore holds the history it serves at `/api/data/v2/weather/`.

**Not a re-fetch.** It diffs first and requests only what is missing — a
complete location costs no call at all. That diff is what makes a re-run
safe, because `store_source_weather` *raises* on an existing past row rather than
skipping it. Idempotence here belongs to the caller, not to the write rule.

**It never touches today.** Today is `fetch_weather`'s row, and
`store_source_weather` permits a rewrite of it — so a backfill that reached today
would silently overwrite the live forecast. The window ends at yesterday
(a later `--until` is clamped), and the write loop additionally skips any
provider day outside the set it asked for.

**The walk is fortnight blocks, newest first, inside a budget.** Open-Meteo
counts weighted calls: one per request up to ten variables and fourteen
days, scaled linearly past either. A backfill request carries 24 variables,
so a fortnight is 2.4 calls and a whole season ~63 — which is why the first
full production run, one season-long request per location, was throttled
after nineteen minutes. So the window is cut into fourteen-day blocks
aligned to the floor and walked newest first; each block is finished across
every selected location before the next begins, with **one request per
location per block** spanning its first missing day to its last (the days
it already holds come back too and are skipped). The run stops before the
request that would overspend `--budget`. Since SNOW-1399 that walk is a
plan (`plan_sweep`): the command enqueues one `backfill_unit_task` per
station-block and each fills its unit with `sweep_block`. A unit still
queued from an earlier run counts against this run's budget and is not
enqueued twice, and a 429 or an outage opens the `open-meteo` breaker so the tasks behind
it leave their units as gaps. A run that stopped partway through a block
resumes it next time, because the locations it finished no longer select. Why this shape:
[`decisions/weather-backfill-sweeps-newest-fortnight-first.md`](decisions/weather-backfill-sweeps-newest-fortnight-first.md).

**The default budget is derived, not fixed.** `backfill.sweep_budget` takes
the free tier's 10,000 calls a day, keeps 10% back, subtracts what
`fetch_weather`'s four runs over the active estate cost (2.4 calls a
location a run), and divides the rest across 24 hourly sweeps — 139 calls a
run at 590 locations, about 57 requests. It shrinks as the estate grows and
reaches zero, doing nothing, once the live fetch needs the whole quota.
Since SNOW-1646 the 10,000 is the `OPEN_METEO_DAILY_CALLS` setting: on a
paid Open-Meteo plan, raise it (production: 33,000) rather than passing
`--budget` every hour.

| Flag | Effect |
|------|--------|
| `--commit` | Enqueue one task per planned station-block. Without it the plan is counted and nothing is asked or written. |
| `--floor DATE` / `--until DATE` | The window, inclusive. Default: `WEATHER_BACKFILL_FLOOR` to yesterday. |
| `--location ID` | Only this active location. Repeatable. |
| `--resort SLUG` | Only this resort's active locations — its linked places and its pin. Repeatable; a slug matching nothing is an error. |
| `--limit N` | Only the N newest of the selected locations. |
| `--budget CALLS` | Weighted calls this run may spend. Default: `sweep_budget`, as above. |
| `--delay SECONDS` | Seconds between one request's start and the next (default 1): the tasks' stagger and their gap on the `open-meteo` slot. 0 disables it. |

A backfilled row carries its daily scalars and its 24 hourly readings, and
**no `forecast[]`** — see
[`decisions/weather-backfill-is-an-admin-action.md`](decisions/weather-backfill-is-an-admin-action.md)
for why, and for what that means on the page.

The same writer backs the **"Backfill missing weather" action on
`LocationAdmin`**, which fills a few selected locations' whole windows
inline — a different walk, capped per run, for a curator fixing a row they
spotted in the changelist's weather-coverage column. A selected location
the service holds no station for is reported as not backfilled.

```bash
uv run python manage.py backfill_weather                 # preview this hour's plan
uv run python manage.py backfill_weather --commit        # enqueue one sweep (what the scheduler runs)
uv run python manage.py backfill_weather --commit \
    --floor 2026-04-10 --until 2026-04-10 --resort verbier --resort zermatt
uv run python manage.py backfill_weather --commit --location 42 --budget 100
```

### `backfill_forecast_history` — buy past runs from Open-Meteo's Previous Runs API

SNOW-1646. Fills `ForecastRecord` history for every storm-grid point and
every active location over three windows — 1 Dec–30 Apr 2024-25,
1 Dec–30 Apr 2025-26 and 1 Nov–8 Dec 2026 — each ending the day before
the owner's first live record. One unit is one owner's window: one
request to `OPEN_METEO_PREVIOUS_RUNS_BASE_URL` asking leads 1 to 6
(`_previous_dayN`) and the day itself, and one
`backfill_forecast_history_task` that writes the window's records in one
transaction, marked `source=BACKFILL`. Leads 1–6 carry no freezing level
and no 700/250 hPa wind; a live record is never overwritten; backfilled
records are never pruned. Why:
[`decisions/backfilled-forecast-records-are-marked-and-kept.md`](decisions/backfilled-forecast-records-are-marked-and-kept.md).

Planned grid points first, newest window first, newest owner first, and
stopped before the unit that would pass the budget. A unit already done
(a backfilled day-itself record on its first and last day, so a
narrower `--floor`/`--until` run does not count for the whole window) or already waiting in the queue is
not enqueued again, so run it until it plans nothing; stopping part way
loses nothing. A window the API answers with no data at all (a point no
model covered then) writes nothing, so it is planned again each run: a
plan that keeps a handful of the same units after a full pass is that
residue, not unfinished work. A 429 or an outage opens the `open-meteo` breaker and the
tasks behind it leave their units for the next run. Not scheduled;
`mcp_runnable`, so run it through `run_command`. Exits non-zero when a task
run inline failed.

A location's unit weighs 4.3 weighted calls a fortnight (43 variables), a
grid point's 4.7 (47): about 105 and 114.5 calls for the three windows.

| Flag | Effect |
|------|--------|
| `--commit` | Enqueue one task per planned unit. Without it the plan is counted and nothing is asked or written. |
| `--budget CALLS` | Weighted calls this run may plan. Default: one day's spare, `daily_spare` — 90% of `OPEN_METEO_DAILY_CALLS` less the live fetches. |
| `--delay SECONDS` | Seconds between one request's start and the next (default 5): the tasks' stagger and their gap on the `open-meteo` slot. |
| `--floor DATE` / `--until DATE` | Narrow every window to this range, inclusive. |
| `--grid-only` / `--locations-only` | Plan one kind of owner. |

```bash
uv run python manage.py backfill_forecast_history                  # preview the plan
uv run python manage.py backfill_forecast_history --commit         # one day's spare
uv run python manage.py backfill_forecast_history --commit --budget 60000
```

### `link_region_centroid_locations` — anchor each region to a Location

Gives every `MicroRegion` with a `boundary` a `Location` at that region's
centroid, which anchors the region in the location estate (SNOW-696).

**Run this immediately after any `loaddata` of the EAWS fixtures, and never
on its own schedule.** `loaddata` resets every column those fixtures do not
carry, and none of them carries `centroid_location` — so a reload NULLs all
461 links and orphans the `Location` rows behind them. That was silent data
loss until SNOW-771, when the reload still ran on every deploy: the command
reported success, and a deploy hours later undid it with nothing in any log
to say so. SNOW-771 took the reload out of both build scripts, so nothing
wipes the links unattended any more — but an operator reloading a fixture
still has to re-link behind it.

**Wholly offline — no network at all.** The coordinate is
`centre_from_bbox(boundary)`, and the boundary is in the fixture; the
elevation is `MicroRegion.centroid_elevation_m`, resolved once by
`refresh_centroid_elevations` and committed. That is what makes a full
re-link affordable to run at will, and it removes the per-environment
backfill entirely — no environment pays for elevation lookups.

SNOW-765 established the coordinate half: `centre` was computed from the
same polygon by the fixture builders, so the two agree value-for-value
across all 461 L4 regions, a property
`tests/regions/management/commands/test_link_region_centroid_locations.py`
asserts against the committed fixtures.

A region whose fixture carries no elevation still links, with a null
`elevation_m` — weather needs a coordinate, not a height. A region whose
boundary cannot be read is logged, counted and skipped; it never aborts the
batch, and the command exits non-zero only on a genuine failure.

**A centroid is not a place anyone goes.** The minted location carries no
name and no kind: it represents the region and sits at whatever elevation
the polygon's middle happens to fall at. Any surface showing it must say
which elevation it represents.

Linking a region *does* have a recurring cost, just not here:
`fetch_weather` walks `Location.objects.active()`, which includes every
`centroid_location`, four times a day. Sizing is in
[`runbooks/region-centroid-backfill.md`](runbooks/region-centroid-backfill.md).

```bash
uv run python manage.py link_region_centroid_locations           # preview
uv run python manage.py link_region_centroid_locations --commit  # apply
```

### `prune_orphan_locations` — sweep anonymous Locations nothing points at

Cleanup for the orphans SNOW-771 left behind. Before its reuse fix, each
deploy's re-link minted a fresh centroid `Location` instead of rebinding to
the existing one, so every deploy stranded 461 rows and their `Weather`.
Staging accumulated three generations in a day.

Only an **anonymous** location with no `ResortLocation`, `MicroRegion`,
resort pin (`Resort.location`), `Favourite`, `FieldObservation` or `Trip`
meeting point is a candidate. A named location is
curated data owned by `import_locations` and is never touched, even when
nothing references it — an unreferenced curated place is a curation
question, not garbage. Deleting a `Location` cascades to its `Weather`,
which is the point: that data describes a place nothing can reach.

Since SNOW-1400 `--commit` enqueues one `prune_orphan_location_task` per
orphan (`apps/locations/services/orphans.py`). Each re-asks `orphaned()`
for its row under a lock, so a location something points at again by the
time it runs is kept. `mcp_runnable`.

```bash
uv run python manage.py prune_orphan_locations           # preview
uv run python manage.py prune_orphan_locations --commit  # enqueue the deletes
```

### `import_suunto_workouts` — bring in the Suunto workouts the webhook missed

SNOW-1652. Walks every `SuuntoConnection` with `import_enabled` (newest
first, `iterate_rows`), skips a reader outside the `suunto_workout_import`
flag, lists their workouts since the later of `import_since` and a week
ago (`GET /v3/workouts`, 50 a page) and keeps each snow workout
(`SUUNTO_WORKOUT_ACTIVITY_IDS`) the `SuuntoImportedWorkout` ledger lacks.
With `--commit` it enqueues one `import_suunto_workout` per workout
through `enqueue_each`, paced at Suunto (`SUUNTO_PACE_S`); each task
downloads the FIT and writes the recorded trip. Without `--commit` it
lists and reports only: an expired or unreadable token is skipped rather
than refreshed, so a read-only run writes nothing. `mcp_runnable`.
Tallies `connections_listed`, `connections_skipped`, `connections_failed`,
`enqueued`, `already_queued`, `failed`; a connection that could not be
listed or a task that failed exits non-zero
([why](decisions/suunto-workouts-arrive-by-webhook-with-a-daily-catch-up.md)).

```bash
uv run python manage.py import_suunto_workouts            # preview
uv run python manage.py import_suunto_workouts --commit   # enqueue the imports
```

### `fill_what3words` — give every Location its three word address

Walks `Location.objects.unaddressed()` and converts each coordinate to the
address for the 3m square it falls in (SNOW-881). It is the primary fill
path: locations arrive from several directions and only some mint through a
service that already reaches the network, so this catches the rest — and
the estate that predates any of them.

**Read the plan and licence position before changing the pacing.**
`convert-to-3wa` is unmetered on every paid plan; the 1,000-a-month
allowance belongs to `convert-to-coordinates`, which Snowdesk never calls,
and a derived address may be stored indefinitely (see
[`what3words-addresses-are-stored-indefinitely`](decisions/what3words-addresses-are-stored-indefinitely.md)).
The `--delay` default of 0.2s therefore paces a burst rather than rationing
a budget.

**No API key is a supported state**, checked before the walk rather than
during it. `convert_to_3wa` answers `None` both for "no key" and for "the
call failed", so walking without one would count every row as a failure and
exit non-zero — alarming a scheduled run in any environment that has simply
not subscribed. The local `WHAT3WORDS_FAKE` is checked alongside the key,
because it answers without one.

Nothing is ever re-converted: a stored address encodes a fixed square and
cannot go stale. A pin that *moves* has its column cleared at the point of
the move, which returns it to the candidate set.

**Since SNOW-1398 it only enqueues**: one `fill_what3words_task` per candidate through
`enqueue_each` (see [`bulk-commands-enqueue-each-row`](decisions/bulk-commands-enqueue-each-row.md)),
so it returns in seconds and is `mcp_runnable`. The task re-reads its row
and returns when it no longer needs work; `--delay` staggers the tasks and
is the gap each waits for on the `what3words` slot (`wait_for_slot`) before it
calls out. A read-only run asks nothing.
A failed conversion opens the `what3words` breaker for five minutes, so the
tasks behind it leave their rows as candidates instead of each failing.

```bash
uv run python manage.py fill_what3words                      # preview
uv run python manage.py fill_what3words --commit             # apply
uv run python manage.py fill_what3words --commit --delay 1.0 # pace harder
```

### `fill_location_elevations` — resolve every Location's elevation

Walks `Location.objects.unresolved()` and asks Open-Meteo for the ground
height at each coordinate (SNOW-732). `elevation_m` is deliberately not a
sheet column — [`locations.md`](locations.md) makes it always derived,
never supplied — so `import_locations` writes every other field and leaves
this one null. That queryset existed from SNOW-700 and was named in two
comments as "how a missing one gets filled in later", with no command
behind it, so every imported location sat at null until this shipped.

**The elevation is a check on the coordinate, not just a value.** A curated
peak's sheet `note` records the height its source claims; the height
Open-Meteo resolves at the pinned coordinate is an independent second
opinion. `--report` compares the two and prints the disagreements over 60 m,
resolving nothing and writing nothing — so a mis-pinned summit surfaces
against a list at curation time rather than on a resort page months later.
The 60 m tolerance is deliberately generous: a resort sheet's
`top_elevation_m` is rounded and often names the highest lift-served point
rather than the summit itself.

`note` is a sheet column with no model field, so `--report` reads the claim
off `apps/locations/data/locations.tsv` and the resolved height from the
database. That is what makes it a comparison of two sources rather than a
row against itself.

Nothing is re-resolved unless asked: a location that already carries an
elevation is skipped, so an interrupted run costs only the rows it had not
reached. `--force` re-resolves everything, which is what a re-pinned
coordinate needs — moving a location leaves a stale elevation behind and
nothing else would notice.

**Since SNOW-1398 it only enqueues**: one `fill_elevation_task` (`apps/locations/services/elevation.py`) per candidate through
`enqueue_each` (see [`bulk-commands-enqueue-each-row`](decisions/bulk-commands-enqueue-each-row.md)),
so it returns in seconds and is `mcp_runnable`. The task re-reads its row
and returns when it no longer needs work; `--delay` staggers the tasks and
is the gap each waits for on the `open-meteo` slot (`wait_for_slot`) before it
calls out. A read-only run asks nothing.
A failed lookup opens the `open-meteo` breaker for five minutes.

```bash
uv run python manage.py fill_location_elevations                  # preview
uv run python manage.py fill_location_elevations --commit         # apply
uv run python manage.py fill_location_elevations --commit --force # re-resolve
uv run python manage.py fill_location_elevations --report         # check pins
uv run python manage.py fill_location_elevations --commit --delay 1.0  # pace harder
```

Flags: `--commit`, `--force`, `--report`, `--delay SECONDS` (default 0.2,
the pause between Open-Meteo lookups).

### `link_resort_locations` — backfill `Resort.location` (one-time, SNOW-1144)

A resort's map pin is its own `Location` — `Resort.location` — written by
`apps.regions.services.resort_pin.set_resort_pin` from every path that
places, moves or clears one: the edit-resorts map overlay, `import_resorts`
and the admin. The service reuses the resort's row, corrects it in place
when the pin moves (so its `Weather` history stays attached), and mirrors
the coordinate onto `Resort.latitude`/`longitude` during the transition. A
pinned resort has weather from the next `fetch_weather` run and nothing has
to be linked by hand. See
[`decisions/location-is-the-primitive.md`](decisions/location-is-the-primitive.md).

This command is the **one-time backfill** for resorts pinned before the
column existed — still only the two mirrored floats. It walks every resort
with a coordinate (countdown names each one) and routes it through the same
service, so the reuse rules are stated once: the anonymous `Location` the
pre-SNOW-1144 command linked through `ResortLocation(is_primary=True)` is
adopted, so the weather already stored against it stays the resort's;
failing that `anchor_location` reuses an anonymous row at the coordinate
(never a user's favourite, observation or trip row), and only then mints
one, height from `base_elevation_m`. Offline (no Open-Meteo call),
idempotent — a resort whose pin `Location` already matches is counted
`unchanged` and not written — and non-zero on any per-resort failure.

**Run by an operator, not by a deploy** — it ships with a `Deploy-Step:`
trailer. A bulk write that a deploy timeout leaves half applied, on three
services deploying concurrently against one database, is why bulk data
writes are management commands rather than data migrations or build steps.

**History.** Before SNOW-1144 the pin and the weather were unconnected, and
this command minted an anonymous `Location` at each geocoded resort's pin and
joined it through an `is_primary` `ResortLocation` — production had **115
geocoded resorts and 4 links** when it was written. Those links are left in
place; the resort page lists the pin first and skips a link to the same row.

**`--check` is the scheduled detector (SNOW-885).** It names every resort
with a coordinate and no pin `Location` (`Resort.objects.unlinked()`), then
exits non-zero if there were any. Since every writer goes through the
service, after the backfill that set is empty by construction; the check
stays because a silent gap is exactly what nothing else would report.

```bash
uv run python manage.py link_resort_locations           # preview
uv run python manage.py link_resort_locations --commit  # apply
uv run python manage.py link_resort_locations --check    # detect only
```

### `refresh_centroid_elevations` — resolve centroid heights into the fixtures

The one manual half of the above, and the only part of a centroid that
cannot be derived offline. Fills `centroid_elevation_m` on every L4 entry in
the four committed EAWS fixtures, one Open-Meteo elevation call per
unresolved region.

Run by a **developer against the committed fixtures**, not per environment —
that is the whole point. Every environment then gets the elevations from the
fixture for nothing. Commit the changed files.

Re-runnable: an entry that already has a value is skipped, so an interrupted
run costs only what it had not reached. Pass `--force` after a fixture
rebuild moves a boundary — a moved centroid leaves a stale elevation behind
and nothing else would notice.

The test suite fails if any region with a boundary is left without an
elevation, so a half-finished run cannot ship.

```bash
uv run python manage.py refresh_centroid_elevations                    # preview
uv run python manage.py refresh_centroid_elevations --commit           # resolve missing
uv run python manage.py refresh_centroid_elevations --commit --force   # re-resolve all
```

Flags: `--commit`, `--force`, `--delay SECONDS` (default 1.0 — paces the
lookups inside Open-Meteo's free-tier rate limit).

### `backfill_route_slope_samples` — sample the terrain under old routes

One-shot backfill for SNOW-910. Every `Route` uploaded before that ticket
has a null `slope_samples`, which means NEVER SAMPLED and draws as a flat
line; this walks each track at the 25 m stride and asks the terrain grid
how steep the ground under it is. Routes uploaded since are sampled by a
background task at upload, so this is only ever the historical set.

**It cannot be a migration.** The work is one HTTP request per terrain
tile a track crosses, against an origin outside the process — a deploy's
`migrate` step must not sit on a table making network calls. Migration
`0005` adds the column and nothing else.

**Read-only means no request, not merely no write.** A preview reports the
candidate count off the queryset and asks the origin nothing, which is
stricter than the usual `--commit` contract because the cost here is
outbound traffic rather than an UPDATE.

A route the sampler could not answer for at all — the origin unreachable
for the whole of it — is left NULL rather than written as a record of
nothing, so a later run picks it up again. That is not counted as a
failure and does not make the command exit non-zero; only a raised error
does. Idempotent: a sampled row is not a candidate.

A sampled row becomes a candidate again when its record lacks a key a later
ticket added: today that is `heights` (SNOW-1043, the terrain model's
height at each boundary — without it the route's profile, legs and totals
are read off the recording device's altimeter). A key holding nulls is an
answer and does not make the row a candidate. `cruxes` (SNOW-911) was
once a second such key; SNOW-1066 removed route cruxes, so a record
without it is current. `backfill_trip_slope_samples` selects on the same
key, and will not copy a source route's record that lacks it.

SNOW-1728 adds `steepest`, the steepest ground within 40 m of each segment, for
routes only and only while `TERRAIN_MSA_TILE_URL` is set
(`stale_route_terrain()`). A record in which one tile was unavailable has no
such key and stays a candidate; the nightly reconcile picks it up. Run the
command once **after** the setting is on: with it empty there is nothing to do.

**Since SNOW-1398 it only enqueues**: one `backfill_route_slopes_task` (`apps/routes/services/slope_segments.py`, at `BULK_TASK_PRIORITY`; uploads keep `_worker_sample_route_slopes` at the default priority) per candidate through
`enqueue_each` (see [`bulk-commands-enqueue-each-row`](decisions/bulk-commands-enqueue-each-row.md)),
so it returns in seconds and is `mcp_runnable`. The task re-reads its row
and returns when it no longer needs work; `--delay` staggers the tasks and
is the gap each waits for on the `terrain-tiles` slot (`wait_for_slot`) before it
calls out. A read-only run asks nothing.
That slot is `TILE_ORIGIN`, shared with `render_ski_tours`. An unanswered
walk opens no breaker (the walk answers None for a track too short to
sample as well as for an outage), but a task honours one the tour render
opened and leaves its row for the next run.

`--delay` defaults to a second between routes (politeness towards the tile
origin, not a limit it imposes); `--limit` takes a first batch so an
operator can watch one before committing to the whole table. Expect a long
run — a 15 km tour is several hundred samples.

**`--unsurveyed`: a one-off after a coverage publish, not a routine
(SNOW-1459).** A record is current once it carries `heights`, even where
part of the line fell outside the grid (`outside_coverage`). When the grid
widens, as `terrain/v2` did to the Alps, those records stay short until
walked again. `--unsurveyed` adds every route whose summary's
`surveyed_m` is below its `sampled_m` (`UNSURVEYED_TERRAIN` in
`apps/routes/services/slope_segments.py`, beside `STALE_TERRAIN`), and its
tasks re-read the row through both, so a duplicate enqueue stays a no-op
once the walk has filled the line. Run it once after the publish, before
the trips command. A route that crosses ground only the global model
covers, or leaves the Alps, stays partly unsurveyed, so a later
`--unsurveyed` run walks it again: harmless repeated work, and the reason
it is not the default or in the nightly reconcile.

```bash
uv run python manage.py backfill_route_slope_samples                  # preview
uv run python manage.py backfill_route_slope_samples --commit         # apply
uv run python manage.py backfill_route_slope_samples --commit --limit 20
uv run python manage.py backfill_route_slope_samples --unsurveyed     # preview, after a coverage publish
uv run python manage.py backfill_route_slope_samples --unsurveyed --commit
```

### `backfill_trip_slope_samples` — give old trips the ground they cross

The same one-shot backfill for `Trip.slope_samples` (SNOW-962). Every trip
created before that ticket has a null, which draws the trip page's line
and height profile flat, and **nothing else would ever fill one in**:
sampling is enqueued at creation only, so rendering an old trip schedules
nothing. Raised by review on the pull request that added the column.

**It copies before it walks, and that is most of the point.** A trip's
snapshot came from a route whose geometry never changes, so where the
source route is still present, already sampled, and its `points` are
identical to the snapshot's, its record answers this trip exactly — at no
cost, where a walk is an HTTP request per terrain tile. The walk is the
fallback for a trip whose route is gone, unsampled, or no longer matches.
All three conditions are load-bearing: `Trip.route` is provenance and may
be null, and a record copied off a different track would paint one
track's steepness onto another's.

Since SNOW-1398 the command only enqueues `backfill_trip_slopes_task`
(`apps/trips/services/slope.py`), one per candidate, and the copy and the
walk both happen in the task. The preview counts candidates only — the
copy-or-walk split is decided by the task, which reads the source route's
points. Only a walking task waits for its turn on the `terrain-tiles`
slot; a copy waits for nothing. Everything else follows the routes command above: read-only
means no request, a walk that learns nothing leaves the row null for a
later run rather than counting as a failure, and a sampled row is not a
candidate.

`--unsurveyed` (SNOW-1459) is the routes command's option for trips: it
adds every current but partly unsurveyed trip, and with it the task copies
the source route's record only when that is not partly unsurveyed itself.
Run it after `backfill_route_slope_samples --unsurveyed`, so most routes
are already walked and their records copy.

```bash
uv run python manage.py backfill_trip_slope_samples                  # preview
uv run python manage.py backfill_trip_slope_samples --commit         # apply
uv run python manage.py backfill_trip_slope_samples --commit --limit 20
uv run python manage.py backfill_trip_slope_samples --unsurveyed --commit  # after the routes pass
```

### `backfill_trip_pace` — give recorded trips their pace record

SNOW-1650. `Trip.pace` is rebuilt inline whenever a trip's recording,
terrain or render changes (`refresh_trip_pace`), so a trip recorded since
then has one. An older recorded trip has a null, and nothing else would fill
it in, so Settings' "Your pace" would not count that day. The command
selects every trip with a recording's start and no record (`needs_pace`)
and enqueues one `backfill_trip_pace_task` per trip through
`enqueue_each`. The task re-reads its row, so it is idempotent. A trip
whose line has no times answers no record and stays a candidate. Pure
computation, no outside call, so no `--delay`; `mcp_runnable`.

```bash
uv run python manage.py backfill_trip_pace                # preview
uv run python manage.py backfill_trip_pace --commit       # enqueue
uv run python manage.py backfill_trip_pace --commit --limit 20
```

### `render_ski_tours` — enqueue a render task per SAC tour

SNOW-1316, replacing SNOW-1288's `backfill_ski_tour_slope_samples`. A
tour's walk (`slope_samples`) and drawing (`track_render`) are
deterministic from SAC's line and the terrain model, so the
reference-data service makes them once, on `SourceSkiTour`, and every
instance copies them from the v2 `ski-tours` feed
(`pull_reference_data`, `apply_ski_items`) instead of walking 2,941 tours
itself. Runs where the service runs: production.

**The command enqueues; the task runner works (SNOW-1345).** One process
walking every tour took over an hour and copied nothing onto the map until
it ended, so a dropped shell lost the lot. `--commit` now enqueues one
`render_tour_task` per candidate (`apps/routes/services/ski_tour_render.py`)
and returns in seconds. Each task re-checks its tour (`needs_render`),
walks and draws it with only its own summit (`tour_summit`), copies it onto
this host's `SkiTour` (`apply_source_tour`). Tasks are enqueued through
`enqueue_each` (SNOW-1397) at priority −50, below alerts and pushes on
the same `default` queue, each `--delay` seconds after the one before
(`run_after`), and a tour that will be walked waits for its slot on the
tile origin (`wait_for_slot`), so walks never start closer than
`--delay`; a redraw asks nothing and does not wait. Under
`ImmediateBackend` (dev, test, staging) they run inline with the same
pause between them. A tour the origin does not answer
for opens a five-minute breaker (`back_off("terrain-tiles")`), and the
tasks after it leave their tours for the next run. A tour whose task is
already waiting is not enqueued again.

Candidates are `tours_to_render(grid)`: a tour whose `render_input_fp`
(the document's `content_hash` plus the terrain grid's identity) is not
the current one, or whose drawing is below `TRACK_RENDER_VERSION`. A stale
drawing is redrawn from the walk it holds, with no request. **Idempotent**:
a second run finds no candidate, and a tour enqueued twice is skipped by
its second task. **An outage writes nothing**: a tour the tile origin does
not answer for stores nothing and is a candidate again the next day. No
terrain grid fails the command, and fails any task that runs without one.
A line too short to walk is `no_terrain`, stored, and settled. The weekly
`import_ski_tours` sync clears all three fields on a tour whose document
changed.

Scheduled daily at 05:30 UTC (`schedule_render_ski_tours`). The panel's
on-open walk stays as the fallback for a tour an instance holds no
drawing for.

```bash
uv run python manage.py render_ski_tours                  # preview
uv run python manage.py render_ski_tours --commit         # enqueue every candidate
uv run python manage.py render_ski_tours --commit --limit 20
```

### `rebuild_track_renders` — store a current render on every track

SNOW-1309. Every `Route`, `Trip` and walked `SkiTour` stores its
`track_render`, written by `store_terrain` with its terrain. This rebuilds
every row whose render is missing or was built below
`TRACK_RENDER_VERSION`. It is pure computation, with no request to any
origin, so no pace. A tour holding no terrain record for its line is
not a candidate, because the tours layer draws SAC's own line for it. Run
after a deploy that changes the builder, as a
`Deploy-Step: rebuild_track_renders --commit` trailer.

Since SNOW-1400 `--commit` enqueues one task per stale row
(`rebuild_route_render_task`, `rebuild_trip_render_task`,
`rebuild_tour_render_task`), each re-reading its row through `stale_q`
under a lock. Tallies `routes`, `trips`, `tours`, `already_queued` and
`failed`. `mcp_runnable`.

```bash
uv run python manage.py rebuild_track_renders            # preview
uv run python manage.py rebuild_track_renders --commit   # enqueue
```

### `find_missed_lifts` — give saved days the lifts they missed in a signal gap

SNOW-1740. A day saved before the stale-fix and queued-gap rules (PR #2080)
can hold a lift ridden out of signal as runs, its climb counted. The file
is gone, so the command looks again on the stored points: for each timed
recording — an uploaded Route, and a Trip holding a file or a Suunto
workout (`gpx_element` set) — it runs `edits.missed_lifts` read-only
(`track.lifts.missed_rides` over the original's points, or the live ones
for a day never edited). Only a ride up a signal gap the upload recorded,
which no stored ride and no lift the owner marked already covers, is
found. Untimed rows are filtered out in the query.

The scan streams the rows with `iterate_rows`, newest first, `.only()` the
fields the check reads, and keeps the matching primary keys as two lists
of ints. Without `--commit` it prints how many routes and tours it would
update and how many rides it would add (none created or deleted), with no
line per row below `--verbosity 2`. With it, it enqueues one task per kept
row through `enqueue_each` at `BULK_TASK_PRIORITY`:
`add_missed_route_lifts_task` (`apps/routes/services/missed_lifts.py`) and
`add_missed_tour_lifts_task` (`apps/trips/services/tours.py`, which also
refreshes the tour's pace). Each locks its row, checks it again and writes
in one transaction (`edits.add_missed_rides`), then queues the terrain
walk when a cut dropped the terrain record, and the lift naming. A second
run finds nothing. Pure computation, so no `--delay`; `mcp_runnable`.
Tallies `routes`, `tours`, `rides`, `created`, `deleted`, `enqueued`,
`already_queued` and `failed`; a row the check fails on, or a task that
fails to enqueue, exits non-zero. Run once per environment, as the
`Deploy-Step: find_missed_lifts --commit` trailer on its commit.

```bash
uv run python manage.py find_missed_lifts            # preview
uv run python manage.py find_missed_lifts --commit   # enqueue
```

### `make_tours` — turn stored routes with times into tours

SNOW-1562. Since that ticket an uploaded GPX with times is a tour (a `Trip`
that has happened, `has_happened` since SNOW-1569, under Trips) and never
a Route. This moves each
route uploaded before it, `started_at` set, across: one tour per route
through `write_tour`, the write `create_tour` makes, carrying the route's
track, recording, terrain record, edit (`original`) and crossed regions,
then deletes the route, all in one transaction per row. The tour is a
copy, not a link to the route
([why](decisions/a-tour-is-a-closed-trip.md)).

Nothing is asked of an outside host: the terrain record and the named lift
kinds come across with the row, and a tour whose route was never walked or
named has the walk and the naming queued, as an upload does. It runs inline
for that reason — a few inserts per row — and is not `mcp_runnable`.

Skips, and keeps, a route behind a share that can still be claimed (the
welcome card's example among them) and one with no finish time. Trips
have no cap (SNOW-1737), so no owner is refused or counted for how many
they have. Tallies `converted`, `skipped` and `failed`, zeros included;
any failure exits
non-zero and leaves that route in place for the next run. A rerun
converts nothing new. Run once on each environment after SNOW-1562
deploys.

```bash
uv run python manage.py make_tours            # preview
uv run python manage.py make_tours --commit   # convert
```

### `adopt_squashed_migrations` — move a pre-squash database onto the squash

SNOW-1739. Records the squashed migrations (`NNNN_squashed`) as applied on a
database built before the migration squash, without running them, so
`migrate` has nothing to redo. Only a database that applied every old
migration is adopted; one that stopped short is refused with a non-zero
exit. A fresh or already adopted database is left alone, so `build.sh` and
`bin/init-worktree` run it before every `migrate`. Old rows are kept.
Tallies `recorded`. Why and how it was proved safe:
[`docs/decisions/migrations-were-squashed-by-adoption.md`](decisions/migrations-were-squashed-by-adoption.md).

```bash
uv run python manage.py adopt_squashed_migrations            # preview
uv run python manage.py adopt_squashed_migrations --commit   # record the rows
```

### `sync_waffle_switches` — reconcile waffle.Switch rows to the manifest

SNOW-1201. The switch counterpart of `sync_waffle_flags` below: reconciles
the DB's `waffle.Switch` rows to `apps/core/fixtures/waffle_switches.json`
by **create + delete only**. A missing switch is created in the manifest's
`active` state, a switch the manifest no longer names is deleted, and an
existing switch is never edited, so an operator's off survives every
deploy. Run by `build.sh` after `sync_waffle_flags`. Tallies `created` and
`deleted`. The first switches are the scheduled jobs' `schedule_<job id>`.

```bash
uv run python manage.py sync_waffle_switches            # preview the diff
uv run python manage.py sync_waffle_switches --commit   # apply it
```

### `sync_waffle_flags` — reconcile waffle.Flag rows to the manifest

Reconciles the DB's `waffle.Flag` rows to the declarative manifest at
`apps/core/fixtures/waffle_flags.json` (SNOW-502) by **create + delete
only** — an existing flag is never edited in place, so an operator's
live admin-tuned targeting (`superusers`, `everyone`, `percent`, …)
always survives a re-run. See [`docs/feature-flags.md`](feature-flags.md)
for the manifest shape and the add/remove-a-flag workflow.

```bash
# Read-only: print the create/delete diff, write nothing.
uv run python manage.py sync_waffle_flags

# Persist the diff (run on every deploy via build.sh).
uv run python manage.py sync_waffle_flags --commit

# Point at an alternate manifest (mainly for tests).
uv run python manage.py sync_waffle_flags --commit --manifest path/to/flags.json
```

Read-only by default; `--commit` persists. `--manifest PATH` overrides
the default manifest path (`apps/core/fixtures/waffle_flags.json`). Respects
`--verbosity`. A missing manifest file, malformed JSON, an entry missing
`name`/`note`, a duplicate `name`, or an unrecognised key all raise a
`CommandError` (non-zero exit).

### `pull_reference_data` — seed an instance from the reference-data service

The v2 client (SNOW-1272, [`data-feed.md`](data-feed.md#pull_reference_data-snow-1272)),
successor to `pull_production_data` below. Pulls places, passes and resorts
whole from `/api/data/v2/`, matched on `source_uuid`, then applies their
tombstones (a row a favourite, trip or field report points at is
detached, not deleted), then what changed in the ski-touring network and
tours since the newest line held (SNOW-1276), then a window of bulletins,
day ratings, SLF's tendencies (`tendencies`, SNOW-999, into `SourceTendency`
by `bulletin_id`; tallied `tendencies_created`/`_updated`/`_unchanged`/
`_failed`) and weather. Since SNOW-1657 it also pulls the storm grid's
points whole, and its live records and storm candidates for the same
window by run day, for the staff storm page; a candidate production no
longer has for a run it served is removed. Since SNOW-1702 it also pulls
each grid point's latest hours (`grid-hourly`, after the records), so the
staff weather page's timeline plays on staging; a point's row is replaced
only by the same or a newer run. `--feeds` (SNOW-1703) pulls only the
feeds it names. A preview (SNOW-1706) only counts, in seconds: per
feed, the rows production serves (one one-row page) against the rows held
here (`queryset.count()`). It reads and writes no row.

```bash
uv run python manage.py pull_reference_data                          # preview: counts
uv run python manage.py pull_reference_data --commit                 # estate + last 14 days
uv run python manage.py pull_reference_data --golden-week --commit   # estate + 9–15 Feb 2026
uv run python manage.py pull_reference_data --feeds grid-hourly      # preview the grid hours
```

`--recent N` (default 14) pulls the time series from N days ago with no
upper bound; `--golden-week` pulls `seed_test_week`'s seven days instead.
Tallies are `<feed>_<outcome>`, zeros included, with `deleted`, `detached`
and `absent` for tombstones, `recomputed`/`skipped` for day ratings,
`skipped` for a grid record or hours whose point is not here and
`deleted` for a storm candidate production no longer has. Last it prints
how many points hold the latest complete run's hours against the 90% of
the grid the timeline needs, tallied as `grid_hours_rows` and
`grid_hours_shortfall`; a shortfall alone does not fail the run, and on a
preview the line counts what is already stored.
Any failed item exits non-zero. It reads `DATA_FEED_URL` (its `/v1/` read
as `/v2/`) and `DATA_FEED_V2_TOKEN` or the client-credentials pair. The
countdown names each place (an unnamed region centre by its regions), and
each day of weather by its place, from the estate the run has just read.
On staging it runs daily at 07:20 UTC as the `snowdesk-staging-data-pull`
Render cron job (SNOW-1281; `pull_production_data` before it).

### `pull_production_data` — pull bulletins, weather and resorts from production's feed

The client of production's data feed (SNOW-1197, [`data-feed.md`](data-feed.md)).
Reads `GET /api/data/v1/` over HTTPS with an OAuth client-credentials token
and applies each item idempotently. A bulletin is replayed through this
database's own `upsert_bulletin`, weather goes through `upsert_weather`
(a recorded past day is kept), and locations and resorts are matched on
uuid and slug. An identical row is tallied `unchanged` and not written.

```bash
uv run python manage.py pull_production_data                      # preview everything
uv run python manage.py pull_production_data --commit             # apply everything
uv run python manage.py pull_production_data --type weather --commit
uv run python manage.py pull_production_data --type bulletins --since 2026-10-01 --commit
```

`--type resorts|bulletins|weather` can be repeated (default all three;
`resorts` brings the curated locations first). `--since` applies to
bulletins and weather. Without it, each type resumes from the start of its
last successful `--commit` run, less an hour, or goes back seven days on
the first pull. Locations and resorts are always pulled whole. Tallies are
`<feed>_<created|updated|unchanged|kept|failed>`, zeros included. Any
failed item exits non-zero. It refuses to run without `DATA_FEED_URL` and
either `DATA_FEED_TOKEN` (a token from `mint_feed_token` below) or
`DATA_FEED_CLIENT_ID` and `DATA_FEED_CLIENT_SECRET`, against a plain-HTTP
remote URL, or against its own site. It never deletes; a wholesale reset
is still `bin/sync-staging-data` below.

A dry run counts a location it would create as present for the weather and
resorts after it, so its report matches what `--commit` would do
(SNOW-1198). Each feed page's lookups are read in one query per kind of
row (SNOW-1199). It ran daily on staging as the `snowdesk-staging-data-pull`
Render cron job (SNOW-1200) until `pull_reference_data` took the job over
(SNOW-1281).

### `mint_feed_token` — mint a data feed token for a cloud dev environment

Run on production (SNOW-1254, [`data-feed.md`](data-feed.md)). Issues an
access token for a **service client** with the `data` scope, bound to this
site's `/api/data/v1/`, carrying no user and expiring after `--days`
(default 90). The token is printed once and stored only as a hash. It is
what a cloud dev environment sets as `DATA_FEED_TOKEN`.

```bash
uv run python manage.py mint_feed_token --client "Cloud dev feed"           # preview
uv run python manage.py mint_feed_token --client "Cloud dev feed" --commit
```

`--client` names the application (default `Cloud dev feed`), and
`--resource` overrides the bound URL. It refuses an unknown application, one
that is not a service client, and `--days` below 1. Tally:
`tokens_minted`. One row is written, so it is exempt from the row countdown.

### `bin/sync-staging-data` — refresh staging's data from production

**Not a management command.** SNOW-729 shipped this as `sync_from_production`,
a row-by-row ORM copy; it pushed ~230 `INSERT … ON CONFLICT` statements
through Django for `bulletins_regionbulletin` alone and put the staging
database into crash recovery. SNOW-736 replaced it with
[`bin/sync-staging-data`](../bin/sync-staging-data), a `pg_dump`/`psql`
script that moves the same rows with one `COPY` per table. The command is
gone. For incremental top-ups, `pull_production_data` above (SNOW-1197) is
the routine route; this script remains the wholesale reset, and it is
listed here because this is where an operator looks for it.

Staging has no scheduler and no task worker, so it never ingests a bulletin
of its own; this is how it gets data.

Copies `PipelineRun`, `Bulletin`, `RegionBulletin`, `RegionDayRating`,
`BulletinGrouping`, `Weather`, and the curated resort estate — `Resort`,
`ResortLocation`, and the `Location` rows a `ResortLocation` or a
`MicroRegion.centroid_location` references.

Copies **no user data** — no `auth_user`, `Account`, passkeys, push
subscriptions, favourites, observations, routes, trips, request logs or
bulletin shares. `pg_dump --table=` names every table explicitly, so the
guarantee comes from not selecting those rows rather than from filtering them
afterwards. That is what makes it safe to run with no anonymisation step, and
it matters because staging sends email inline (`ImmediateBackend`).

`locations_location` is the one **mixed** table — a resort's village/mid/peak
and a region centroid sit alongside a row per saved favourite and per field
report — so it is streamed through a filtered `\copy` restricted to the
curated ids. The filter is a subquery inside production, so a user's saved
position is never read at all. `weather_weather` is filtered by the same
subquery, so the two cannot drift apart.

Rows are cleared with ordered `DELETE`s, not `TRUNCATE`:
`regions_microregion.centroid_location_id` references
`locations_location`, and `TRUNCATE`'s foreign-key check is *structural*, so
it would refuse unless the region table went too. Staging's own favourites,
field observations, trips and bulletin shares reference the copied set and
are cleared without being restored; its user accounts, passkeys and routes
are untouched.

```bash
# Read-only: report what would be copied, write nothing.
./bin/sync-staging-data

# Persist the copy.
./bin/sync-staging-data --commit
```

Read-only by default; `--commit` persists. There is no `--since-days` or
`--only` — every listed table is cleared and reloaded whole, which is what
makes `COPY` viable.

Requires `DATABASE_URL` and `PRODUCTION_DATABASE_URL`, the latter pointing at
a **read-only** production role. `regions_microregion` primary keys must match
across the two databases; the script re-checks that on every run, because a
mismatch would mis-attribute every bulletin silently.

**There is no scheduled run.** `snowdesk-staging-data-sync` ran it at
07:20 UTC until 2026-08-27 and has since been deleted; staging's daily
refresh is the `snowdesk-staging-data-pull` cron job
(`pull_reference_data`), and this script is the manual wholesale reset. Full setup and triage:
[`runbooks/refresh-staging-from-production.md`](runbooks/refresh-staging-from-production.md).

### One-off operational commands

These are not scheduled. Reach for them after a code change or data
incident that invalidates derived state:

- `rebuild_render_models --commit` — after bumping `RENDER_MODEL_VERSION`.
  Enqueues one task per stale `Bulletin` (AGENTS.md command rule 7, SNOW-1346); each task
  re-derives its render model and recomputes its day ratings. The bump's
  commit carries a `Deploy-Step: rebuild_render_models --commit` trailer:
  since SNOW-1342 no request rebuilds a stale model, so until this runs a
  stale bulletin shows the error card
  ([why](decisions/read-paths-never-read-raw-data.md)).
- `rebuild_source_render_models --commit` — the same, for the render
  models the weather service stores on `SourceBulletin` and serves in the
  bulletins feed, and for the day ratings it computes from them
  (`SourceDayRating`, SNOW-1270). Run on production after a
  `RENDER_MODEL_VERSION` or `DAY_RATING_VERSION` bump, and once when
  SNOW-1270 first deploys: rows stored before it carry no model, no index
  and no ratings. Like its sibling it only enqueues (AGENTS.md command rule 7, SNOW-1346):
  one task per stale `SourceBulletin`, one per stale `SourceDayRating`.
  Their order is convention, not a dependency
  ([why](decisions/day-ratings-are-recomputed-inside-each-rebuild-task.md)).
- *Retired by SNOW-1337:* `reformat_mf_comments`, `rekey_meteofrance_bulletins`,
  `backfill_pdf_urls` and `backfill_bulletin_source`. Each was a finished
  one-off that rewrote or read `Bulletin.raw_data`, which the same ticket
  dropped (the CAAML stays in ingest's `SourceBulletin`). Their last
  versions are in git history.
- *Retired by SNOW-1396:* `backfill_bulletin_groupings`,
  `backfill_bulletin_target_dates`, `backfill_location_short_ids`,
  `backfill_resort_slugs`, `backfill_observation_locations`,
  `backfill_crossed_regions`, `copy_weather_to_service`,
  `relink_bulletin_regions`, `purge_legacy_meteofrance_bulletins`,
  `purge_degenerate_bulletin_groupings` and the three
  `uppercase_*_choice_values`. Each was a one-off backfill or repair whose
  work is done, and whose ongoing case the write path now covers. One-off
  commands are deleted once spent rather than kept. Their last versions are
  in git history.
- `reload_meteofrance_from_xml --commit` and then
  `purge_pdf_meteofrance_bulletins --commit` — once per environment, to
  replace the 2025/26 French season scraped from BRA PDFs with the same
  season read from the BRA archive's XML on data.gouv.fr (SNOW-1539). The
  reload enqueues one `load_meteofrance_day_task` per day, 4 November 2025
  to 22 May 2026, each running the Météo-France pipeline for that day; its
  read-only run counts the days and the French rows held in the window,
  from PDFs (`SourceBulletin.objects.pdf_derived`) and from XML. The purge
  walks the PDF rows, pairs each with its XML sibling (same region code and
  day, no `customData.MF.source_file`, published within 15 minutes, applied
  as a `Bulletin`) and enqueues one `purge_pdf_bulletin_task` per pair,
  which deletes both of the PDF bulletin's rows and recomputes the day
  ratings it governed. A PDF row with no sibling is counted and kept.
  `--commit` refuses while a paired bulletin is shared unless
  `--allow-orphaned-shares`. Both are `mcp_runnable`. Order, counts and
  where to run each: [the runbook](runbooks/reload-meteofrance-from-xml.md).
  Retire both once production has run them (SNOW-1396's rule).
- `recompute_day_ratings --commit` — after a `DAY_RATING_VERSION` bump
  (`--all` after a policy change made without one). Enqueues a recompute
  of each stale `RegionDayRating`.
- `round_grouping_boundaries --commit` — once per environment after the
  deploy that ships SNOW-1788. Rounds each `BulletinGrouping.boundary` stored
  before then to 6 decimal places; ingest rounds new ones. `mcp_runnable`; a
  second run changes nothing. Retire it once production has run it
  (SNOW-1396's rule). Follow it with `warm_map_feeds --from <day> --commit`.

  Flags: `--commit`.
- `fetch_bulletins --source <src> --start-date <YYYY-MM-DD> --commit` —
  to backfill bulletins after a multi-day outage. Add `--delay 5` for
  multi-year backfills to stay polite to the public APIs.
- `audit_resort_regions --commit` — after editing resort coordinates or
  region polygons; re-FKs mismatched resorts and rewrites
  `apps/regions/data/resorts.tsv` (full description under the
  `fetch_bulletins` block below).

  Flags: `--commit`.

### Health checks (read-only)

- `dump_settings` — print every environment-derived setting with secrets
  redacted, plus any validation problem, so "what is this environment
  actually configured with" does not mean reading the Render dashboard
  field by field (SNOW-580). The rows come from
  `apps.core.settings_spec.SETTINGS_SPEC`, the same spec the
  `core.settings` system check validates, so the dump and the deploy gate
  can never disagree. Read-only by construction — no `--commit` flag,
  because there is nothing to commit.

  ```bash
  # Everything, secrets redacted.
  uv run python manage.py dump_settings

  # Just what is broken — useful against a service whose deploy is failing.
  uv run python manage.py dump_settings --problems-only

  # Include each setting's purpose.
  uv run python manage.py dump_settings -v 2
  ```

  Secrets print as `***redacted***` — never a prefix or a hash, because a
  leaked prefix is still a leak in a pasted support thread. A setting that
  is empty prints `(unset)`, so "I forgot this" is visually distinct from
  "this is set to something".

- `monitor_query_counts` — diff against the committed query-count baseline
  (`perf/query_counts.txt`). Runs in CI; locally surfaces regressions
  before a PR. The one command under this heading that is not read-only in
  every mode: `--commit` rewrites the baseline file, which is how an
  intentional change is accepted. It writes a repository file, never a
  database row, so the new numbers land in the PR diff where a reviewer
  sees them.
- `diagnose_region_coverage` — partitions every fixture region into
  A/B/C buckets (has ratings / missing rating but present in raw /
  never seen). Run after a pipeline outage to confirm coverage has
  recovered.
- `report_route_passages` — sweeps SNOW-964's four no-fall passage
  thresholds over every sampled `Route` and reports what each setting
  would mark: a gate sweep (40/45/50/55°), a gate × floor sweep at the
  shipped 25 m minimum, the alignment split at three tolerances, and a
  fall-line sweep. The instrument the shipped constants are tuned with,
  so re-run it before moving any of them.

  **The fourth table is the only one counted in the tolerance's own
  unit** (SNOW-971). The other three count passages, which is right for
  the gate, the floor and the minimum — but `FALL_LINE_TOLERANCE_DEG`
  acts on a *segment* and the coverage vote sits between the two, so
  `crossing` has two routes to victory (the tolerance's residue and the
  tie-break) and a passage-level count cannot say which produced a
  figure. The first staging run showed exactly that: 0/0/10 at every one
  of 20, 30 and 40°. So the fall-line sweep histograms the per-segment
  angle between track bearing and `aspect_deg` over every segment inside
  a shipped-threshold passage, in 10° buckets — chosen because 20/30/40
  and their mirrors at 140/150/160 all land on a bucket edge, so the
  rows either side of a candidate are what moving to it would
  reclassify. Segments nothing could measure are counted on their own
  line rather than dropped. The alignment table above it gains an `of
  which tied` column, which is a **subset** of `crossing` and not a
  fifth category. Trips are excluded — a trip's record is a verbatim
  snapshot of a route's and would weight one route by its party size.
  Pure SELECT, and **never exits non-zero**: a distribution cannot be
  wrong, which is what separates this from `diagnose_region_coverage`
  above. The sweeps re-run the derivation over a record already in
  memory rather than querying again, which is possible only because
  `route_passages` takes its thresholds as keyword arguments.

  ```bash
  # The four tables.
  uv run python manage.py report_route_passages

  # Plus a per-route block naming each passage at the shipped defaults.
  uv run python manage.py report_route_passages -v 2

  # A first batch, on a large table.
  uv run python manage.py report_route_passages --limit 50
  ```

  Flags: `--limit N` (default: 0, meaning every sampled route).

- `parse_wet_snow_coverage` — reports the hit rate of the wet-snow prose
  parser over the local bulletin archive. For each `(lang, source)` pair
  that contains wet-snow or gliding-snow problems it prints counts for
  total wet-snow problems, unstructured problems, and how many the prose
  parser resolved. Pure SELECT — never writes to the database.

  ```bash
  # Scan all sources.
  uv run python manage.py parse_wet_snow_coverage

  # Restrict to one source.
  uv run python manage.py parse_wet_snow_coverage --source slf

  # Verbose: also show already-structured count per row.
  uv run python manage.py parse_wet_snow_coverage --verbosity 2
  ```

  Flags: `--source {slf,albina,meteofrance}` (default: all sources).

### `fetch_bulletins` — ingest bulletins from the three providers

`--source` is required. Pass one or more provider names (case-insensitive);
both space-separated (`--source slf albina`) and repeated flags
(`--source slf --source albina`) are accepted. Duplicates are silently
deduplicated.

The cron invocation for the standard nightly run is:
`fetch_bulletins --source slf albina meteofrance --commit`

**Each bulletin is stored, then applied** (SNOW-1250). With `--commit`, a
fetched bulletin is first written to ingest's own `SourceBulletin` — only
when its CAAML hash has changed, so a re-fetch is free — and the stored row
is then applied to `Bulletin` through `apply_feed_item`, the same step and
the same wire item `pull_production_data` applies on staging. A bulletin is
skipped when `Bulletin` already holds that CAAML and PDF link; a known id
whose content changed is now updated without `--force`. `--force` rewrites
regardless, and re-resolves the PDF link.

**Météo-France walks the window too** (SNOW-1538). DPBRA's live API serves
only today's issue, so each day of the window before today (Paris) is read
from Météo-France's open-data BRA archive on data.gouv.fr: the issue day
before it and the day itself are listed (`METEOFRANCE_ARCHIVE_LIST_URL`, an
S3 ListObjectsV2 endpoint) — an afternoon issue covers the next day, a
morning refresh its own — every XML whose name says it covers the day is fetched (`METEOFRANCE_ARCHIVE_FILE_URL`) and
translated, and the bulletins that cover the day for a configured massif are
stored under the same ids the live API gives them. A failed listing fails its
day; a failed file fails that file. When the window reaches today the live
API is fetched after; the command's end, today in UTC, counts as reaching
today in Paris, so a run just after midnight Paris still fetches it. The archive needs no key, so a past-only window runs
without `METEOFRANCE_API_KEY`. The default start for Météo-France is capped
at yesterday, so each hourly run re-reads yesterday: an issue the live API
replaced before a run saw it is picked up, and so is a PDF link, which the
archive uploads the day after the issue and is filled in on a later run.
A file is not fetched when its name settles it: a massif outside
`METEOFRANCE_MASSIF_IDS`, or an issue already stored with its PDF link (one
query per day; `--force` fetches every file).
`--local-mirror` reads only the mirror, whatever the window. A read-only
Météo-France run reports what it would create and what is already stored
(the `would_create` and `skipped` counts).

**SLF also collects the tendency bulletins** (SNOW-999). After the walk's
outcome is reported, the SLF source asks SLF's single-bulletin endpoint
(`SLF_API_BULLETIN_URL`) for the bulletins in force 24 h ahead and stores
the tendencies in ingest's `SourceTendency`, never as bulletins
([why](decisions/a-tendency-is-not-a-bulletin.md)). It is tallied as
`slf_tendency_created`, `slf_tendency_updated`, `slf_tendency_unchanged` and
`slf_tendency_failed`, zeros included; a read-only run counts and writes
nothing. It is skipped, with zero tallies, when the window ends before today
(a past `--date`), under `--local-mirror`, or while `SLF_API_LEGACY_URL` is
set. A `PARTIAL` walk still collects it; a `FAILED` walk does not. A failed
request, or a tendency that cannot be stored, exits non-zero and marks the
command run failed; the SLF `PipelineRun` stays the record of the walk alone.

Each source's run is one `PipelineRun`, finished in one of three states:
`SUCCESS`; `PARTIAL` when it completed but `records_failed > 0` — a bulletin
that could not be stored, a render model, day rating or grouping outline
that could not be (re)built (SNOW-1228); or `FAILED` when the pipeline
itself raised. A `PARTIAL` run still writes the `--stash` archive, and then
exits non-zero with a `CommandError` naming the failed count, exactly as
before — the status only stops the run register calling it a success
([why](decisions/a-run-with-failed-records-is-partial.md)).

```bash
# Read-only walk, start date derived from DB for each source:
#   - populated DB: (latest bulletin valid_from day) → today
#                   (same-day overlap so morning-updates / prior-evening
#                    re-issues are refetched; duplicates are ignored)
#   - empty DB:     SEASON_START_DATE → today (first-run backstop)
#   - meteofrance:  the start is at most yesterday (Paris); past days are
#                   read from the BRA archive on data.gouv.fr (SNOW-1538)
#   - albina:       the start is at most 3 days back (SNOW-1566)
# Useful as a "what would happen?" probe before committing.
uv run python manage.py fetch_bulletins --source slf
uv run python manage.py fetch_bulletins --source albina
uv run python manage.py fetch_bulletins --source meteofrance
uv run python manage.py fetch_bulletins --source slf albina meteofrance

# Persist the same gentle-default window (typical cron shape).
uv run python manage.py fetch_bulletins --source slf albina meteofrance --commit

# Today only.
uv run python manage.py fetch_bulletins --source slf --today --commit
uv run python manage.py fetch_bulletins --source albina --today --commit
uv run python manage.py fetch_bulletins --source meteofrance --today --commit

# Single day (typical one-off shape).
uv run python manage.py fetch_bulletins --source slf --date 2024-06-15 --commit
# A past Météo-France day, from the BRA archive (no API key needed).
uv run python manage.py fetch_bulletins --source meteofrance --date 2026-11-13 --commit

# Explicit window — overrides the smart default. End is always today (UTC);
# there is no --end-date flag.
uv run python manage.py fetch_bulletins --source slf --start-date 2024-01-01 --commit

# Re-pull existing rows.
uv run python manage.py fetch_bulletins --source slf albina meteofrance --commit --force

# Capture every fetched bulletin into each source's on-disk archive
# (deduped by bulletinID, sorted ascending by validTime.startTime).
# Independent of --commit: combine for full-fidelity capture, or use
# --stash alone to refresh the archive without DB writes.
uv run python manage.py fetch_bulletins --source slf albina meteofrance --stash
uv run python manage.py fetch_bulletins --source slf albina meteofrance --commit --stash

# Bootstrap an empty local DB against the on-disk archive instead of the
# live API. Requires the dev server to be running (SLF/ALBINA) or a local
# file:// mirror directory (Météo-France) to be configured:
#   SLF:          settings.SLF_API_LOCAL_MIRROR_URL
#   ALBINA:       settings.ALBINA_API_LOCAL_MIRROR_URL
#   Météo-France: settings.METEOFRANCE_API_LOCAL_MIRROR_URL (file:// URI)
uv run python manage.py fetch_bulletins --source slf --local-mirror --commit
uv run python manage.py fetch_bulletins --source albina --local-mirror --commit
uv run python manage.py fetch_bulletins --source meteofrance --local-mirror --commit
uv run python manage.py fetch_bulletins --source slf albina meteofrance --local-mirror --commit

# Multi-year backfill — pace API calls to be a good citizen on the
# public, no-auth SLF API. The delay applies between page/CDN fetches,
# not between individual bulletins.
uv run python manage.py fetch_bulletins --source slf \
    --start-date 2014-11-01 --delay 5 --commit

# Flags:
#   --source {slf,albina,meteofrance} [...]
#                            required. One or more providers (case-insensitive):
#                            'slf' (SLF CAAML API), 'albina' (avalanche.report CDN),
#                            or 'meteofrance' (Météo-France DPBRA APIM for
#                            today, the BRA archive for a past day).
#                            Space-separated or repeat the flag.
#                            Duplicates are deduplicated.
#   --start-date YYYY-MM-DD  default: latest DB bulletin's valid_from day per
#                            source (at most yesterday for meteofrance), or
#                            settings.SEASON_START_DATE when empty.
#                            Mutually exclusive with --date and --today.
#   --date       YYYY-MM-DD  shortcut for a single-day window; sets both
#                            start and end to the given date. Mutually
#                            exclusive with --start-date and --today.
#   --today                  shortcut for today-only fetch. Mutually exclusive
#                            with --start-date and --date.
#   --commit                 persist; omit for a read-only run
#   --force                  upsert existing bulletins instead of skipping
#   --local-mirror           use the dev-only mirror URL for every requested
#                            source. Errors out if the mirror URL setting is
#                            not configured for that source.
#   --stash                  append fetched bulletins to each source's archive
#   --delay      SECONDS     default 0 (no pause). Sleep N seconds between
#                            successive API page fetches. Intended for
#                            multi-year backfills where pacing matters.

# One-off archive rebuild script (not a management command):
#   python scripts/fetch_albina_archive.py [--start-date YYYY-MM-DD]
#                                          [--end-date YYYY-MM-DD]
#                                          [--regions AT-07 IT-32-BZ IT-32-TN]
#   Overwrites apps/bulletins/local_mirrors/albina_archive.ndjson from the live ALBINA CDN.
#   Incremental additions handled by: fetch_bulletins --source albina --stash

# Rebuild the render model on stale bulletins (render_model_version < RENDER_MODEL_VERSION).
# AGENTS.md command rule 7 (SNOW-1346): --commit only ENQUEUES one rebuild_bulletin_task per
# bulletin, at priority -50, and returns; each task re-checks its row (a
# current one is skipped, so a duplicate enqueue is a no-op), rebuilds the
# model and danger_levels from the service's stored CAAML, and recomputes RegionDayRating for
# every (region, day) it governs in the same transaction. Prints
# "<pk> <source> <day> <bulletin_id>" per bulletin, newest first. Tallies
# enqueued / failed; failed counts tasks that come back FAILED under an
# inline backend (dev, test, staging), and exits non-zero when > 0. On
# production's queued backend, re-run the preview to see what is still stale.
uv run python manage.py rebuild_render_models           # read-only
uv run python manage.py rebuild_render_models --commit  # enqueue

# Flags: --commit, --all (every row, forced), --bulletin-id <id> (single row,
#   forced), --batch-size N (streamed-queryset iterator chunk size, default
#   500, SNOW-602), --skip-day-ratings (tasks rebuild without refreshing
#   RegionDayRating)

# Rebuild the service's stored render models (SourceBulletin, SNOW-1270): the
# rows whose render_model_version predates RENDER_MODEL_VERSION, failed builds
# and never-indexed rows included, or every row (forced) with --all. Rule 7
# (SNOW-1346): --commit only ENQUEUES — one rebuild_source_bulletin_task per
# row, which rebuilds it and recomputes the SourceDayRating of every
# (region, day) it governed before or governs now, then one
# refresh_source_day_rating_task per rating computed under an older
# DAY_RATING_VERSION. All at priority -50; each re-checks its row. A changed
# row moves its updated_at, so the feeds serve it again. Tallies enqueued /
# day_ratings_enqueued / failed and exits non-zero when a task run inline
# fails. Read-only by default.
uv run python manage.py rebuild_source_render_models           # read-only
uv run python manage.py rebuild_source_render_models --commit  # enqueue

# Re-derive this instance's RegionDayRating rows under the current policy
# (DAY_RATING_VERSION): min/max come from an elevation-band split (distinct
# all_day band keys) or, failing that, a time-period split (afternoon level
# above morning level); otherwise min_rating = max_rating = headline danger
# key. The instance counterpart of rebuild_source_render_models' stale-rating
# refresh. By default only rows computed under an older version; --all takes
# every row. Rule 7 (SNOW-1400): --commit only ENQUEUES one
# recompute_day_rating_task per row at priority -50, each re-checking its
# row and taking the bulletin rebuild's sorted rating lock. mcp_runnable.
# Read-only by default.
uv run python manage.py recompute_day_ratings                    # read-only
uv run python manage.py recompute_day_ratings --commit           # enqueue the stale rows
uv run python manage.py recompute_day_ratings --all \
    --start-date 2026-01-01 --end-date 2026-04-30 --commit          # every row in a window

# Flags: --commit, --all, --start-date YYYY-MM-DD, --end-date YYYY-MM-DD

# Compare SQL query counts against the committed baseline (SNOW-13).
# Read-only by default — --commit rewrites perf/query_counts.txt.
uv run python manage.py monitor_query_counts           # CI / local gate
uv run python manage.py monitor_query_counts --commit  # accept new counts

# Recompute the derived centre, bbox and boundary on the L1/L2 entries of
# apps/regions/fixtures/eaws_CH.json from the union of their L4 children, and
# (SNOW-583) basemap_download on every L4 entry. Run after editing that
# fixture (e.g. when EAWS publishes a new season). Read-only by default;
# --commit to write the consolidated fixture.
uv run python manage.py refresh_eaws_fixtures           # diff-only
uv run python manage.py refresh_eaws_fixtures --commit  # persist

# Diagnose RegionDayRating coverage gaps (SNOW-48). Pure SELECT — never
# writes. Partitions every fixture region into A/B/C buckets:
#   A: has at least one RegionDayRating row
#   B: appears in a raw bulletin's properties.regions but has no rating row
#      (local-bug suspect)
#   C: never appears in any raw bulletin (upstream-gap suspect)
uv run python manage.py diagnose_region_coverage                       # whole archive
uv run python manage.py diagnose_region_coverage --date 2026-04-15     # single day
uv run python manage.py diagnose_region_coverage --verbose-table       # add per-region table

# Flags: --date YYYY-MM-DD (single day), --verbose-table (per-region table)

# Re-emit apps/regions/data/resorts.tsv from the current DB rows (SNOW-74,
# SNOW-817). Use after a session of placing resort coordinates via the
# in-map editor at /map/?edit=resorts — without this step, edits live only in
# that environment's database. Read-only by default; --commit writes the
# file. Keeps existing rows in place (so a re-pin is a one-line diff), writes
# retired resorts with their status, retired_at and retired_note (SNOW-1404),
# and carries retired sheet rows the DB lacks through verbatim. This is the
# DB -> sheet half of the resort round trip;
# import_resorts is the other half.
uv run python manage.py dump_resorts_sheet           # preview diff only
uv run python manage.py dump_resorts_sheet --commit  # write the sheet

# Detect Resort → MicroRegion FK mismatches (SNOW-178). For every geocoded
# Resort, builds a Point(lon, lat) and tests which MicroRegion.boundary
# polygon contains it. Three buckets:
#   (a) FK correct — silent unless --verbosity 2
#   (b) FK wrong, correct region found — printed as actionable mismatch
#   (c) Point outside every polygon — warning; never auto-fixed
# Exits non-zero when bucket-(b) is non-empty and --commit was not passed.
# --commit re-FKs bucket-(b) resorts and calls dump_resorts_sheet's writer
# to refresh apps/regions/data/resorts.tsv. Review the diff and commit it;
# other environments pick it up on their next import_resorts --commit.
uv run python manage.py audit_resort_regions           # detect FK drift
uv run python manage.py audit_resort_regions --commit  # fix FKs + sheet

# Export a CSV of day-character labels and the inputs that feed the
# five-rule cascade in apps.bulletins.services.render_model.compute_day_character.
# One row per Bulletin. Pure SELECT — defaults to stdout, --output PATH
# writes a file. Use --lang/--start-date/--end-date to narrow the scan.
uv run python manage.py export_day_character_csv > dc.csv               # whole archive
uv run python manage.py export_day_character_csv --lang de > dc-de.csv  # one language
uv run python manage.py export_day_character_csv \
    --start-date 2026-01-01 --end-date 2026-01-31 --lang de --output dc.csv

# Flags: --output PATH, --start-date YYYY-MM-DD, --end-date YYYY-MM-DD, --lang LANG

# Build (or rebuild) apps/regions/fixtures/eaws_CH.json from EAWS source files
# (source: https://gitlab.com/eaws/eaws-regions — CC0):
#   reference_data/eaws/micro-regions/CH_micro-regions.geojson  — EAWS L4 IDs + geometry
#   reference_data/eaws/names/de.json                           — EAWS canonical German names
# L1/L2 name_native/name_en are carried through from the existing fixture
# (hand-maintained; EAWS does not publish names for CH L1/L2 prefixes).
# Produces 9 L1 MajorRegion, 21 L2 SubRegion, 149 L4 MicroRegion entries.
# Neighbour graph computed from GeoJSON geometry via Shapely buffer-intersects.
# Read-only by default — pass --commit to write the fixture.
uv run python manage.py build_switzerland_fixture          # preview only
uv run python manage.py build_switzerland_fixture --commit # write fixture

# Load the committed fixture into a local DB (no deploy loads it — see
# "Region fixtures" above):
uv run python manage.py loaddata apps/regions/fixtures/eaws_CH.json

# Flags: --commit (write fixture; omit for a read-only summary)

# Build (or rebuild) apps/regions/fixtures/eaws_FR.json from three source files:
#   reference_data/eaws/micro-regions/FR_micro-regions.geojson  — EAWS L4 IDs + geometry
#   reference_data/eaws/names/fr.json (+ en.json)               — EAWS canonical names
#   reference_data/meteofrance/liste-massifs.geojson            — MF mountain groupings
# Produces 4 L1 MajorRegion, 4 L2 SubRegion, 35 L4 MicroRegion entries.
# Read-only by default — pass --commit to write the fixture.
uv run python manage.py build_france_fixture          # preview only
uv run python manage.py build_france_fixture --commit # write fixture

# Load the committed fixture into a local DB (no deploy loads it — see
# "Region fixtures" above):
uv run python manage.py loaddata apps/regions/fixtures/eaws_FR.json

# Flags: --commit (write fixture; omit for a read-only summary)

# Build (or rebuild) apps/regions/fixtures/eaws_AT.json from vendored EAWS source files
# (source: https://gitlab.com/eaws/eaws-regions — CC0):
#   reference_data/eaws/micro-regions/AT-02_micro-regions.geojson.json … AT-08_micro-regions.geojson.json
# Produces 7 L1 MajorRegion (one per Austrian state), N L2 SubRegion, N L4 MicroRegion.
# Read-only by default — pass --commit to write the fixture.
uv run python manage.py build_austria_fixture          # preview only
uv run python manage.py build_austria_fixture --commit # write fixture

# Load the committed fixture into a local DB (no deploy loads it — see
# "Region fixtures" above):
uv run python manage.py loaddata apps/regions/fixtures/eaws_AT.json

# Flags: --commit (write fixture; omit for a read-only summary)

# Build (or rebuild) apps/regions/fixtures/eaws_IT.json from vendored EAWS source files
# (source: https://gitlab.com/eaws/eaws-regions — CC0):
#   reference_data/eaws/micro-regions/IT-21_micro-regions.geojson.json … (7 files)
# Produces 7 L1 MajorRegion, N L2 SubRegion, N L4 MicroRegion.
# Read-only by default — pass --commit to write the fixture.
uv run python manage.py build_italy_fixture          # preview only
uv run python manage.py build_italy_fixture --commit # write fixture

# Load the committed fixture into a local DB (no deploy loads it — see
# "Region fixtures" above):
uv run python manage.py loaddata apps/regions/fixtures/eaws_IT.json

# Flags: --commit (write fixture; omit for a read-only summary)
```

`SEASON_START_DATE` is read from the environment in
`config/settings/base.py` (default: `2025-11-01`) and is the first-run
backstop: when a source has no bulletins in the DB, `fetch_bulletins`
falls back to `SEASON_START_DATE` so the full snowpack build-up is
captured. Once the DB has bulletins for a source, `fetch_bulletins`
prefers the gentler default of "start at the latest bulletin's
`valid_from` day" so scheduled runs only re-walk a small same-day
overlap (duplicates are ignored downstream — it's the fetch that's being
optimised).

**Scheduler note:** `fetch_bulletins` is invoked by the `snowdesk-scheduler`
Background Worker via `schedule.py` — see the Operational requirements section
at the top of this file. To add or change sources, update `_run_fetch_bulletins` in `schedule.py`
and redeploy the worker.

---

## Development & one-shot setup commands

These commands never run on a schedule. `dev_magic_link` is dev-only and
refuses to run unless `DEBUG=True`; `mint_vapid_keypair` is a one-time
bootstrap command intended for production setup (dry-run by default, like
every other command here).

- `dev_magic_link` — prints a ready-to-open magic-link URL for an
  account so that the subscription / passkey flow can be tested
  locally without a working SMTP stack. Creates the account (verified)
  if one does not already exist. Refuses to run when `DEBUG` is `False`.

  ```bash
  uv run python manage.py dev_magic_link --email you@example.com
  ```

  Flags: `--email EMAIL` (required).

- The two well-known local dev accounts (superuser `admin@snowdesk.dev` and the
  active, CH-4115-subscribed normal user `dev@snowdesk.dev`) are seeded by
  `seed_test_data` as the `user` model — run `seed_test_data --include user` to
  create just them, or `--all` to get them alongside the full dataset. The former
  standalone `seed_dev_users` command was folded into `seed_test_data` (SNOW-454).
  Credentials: `docs/worktrees.md`.

- `mint_vapid_keypair` — generates a VAPID P-256 keypair for Web Push
  and writes the raw private scalar (single-line URL-safe-base64) to the
  secret file at `VAPID_PRIVATE_KEY_PATH`. Dry-run by default; pass
  `--commit` to write to disk. Refuses to overwrite an existing file —
  delete it manually to rotate (rotating invalidates every live
  `PushSubscription` row). Prints the `VAPID_PUBLIC_KEY` and
  `VAPID_CLAIM_EMAIL` values ready for pasting into the Render
  environment tab.

  ```bash
  # Dry-run — shows what would be generated without touching disk.
  uv run python manage.py mint_vapid_keypair

  # Generate a real keypair and write the secret file.
  uv run python manage.py mint_vapid_keypair --commit

  # Show the PEM rendering alongside the scalar (for human inspection only).
  uv run python manage.py mint_vapid_keypair --commit --verbosity 2
  ```

  Flags: `--commit` (write the secret file; omit for a read-only run).

---

---

## Local DB bootstrap

Two paths for seeding a fresh local development database:

### `bin/bootstrap-dev-db` — one-command seed (mirrors required)

Runs migrate, loads all region/resort fixtures, and fetches bulletins from
all three providers via the local mirrors — SLF and ALBINA served by the
running dev server, Météo-France read from a directory on disk.

**Prerequisites:**

1. The Django dev server running on :8000 — the SLF and ALBINA local
   mirrors are NDJSON archives served by dev-only views in the running
   server.
2. `METEOFRANCE_API_LOCAL_MIRROR_URL` — defaults in development to the
   committed sample, `docs/research/meteofrance/bulletins-2026-05-18/`,
   which holds the French massifs issued for 2026-05-18, so nothing needs
   setting on a fresh checkout. Override it in `.env` to point elsewhere,
   as an absolute three-slash `file:///` URI of a directory of
   `massif-NNN.xml` files. Météo-France's mirror is read straight from
   disk, not via the server; under `--local-mirror` no
   `METEOFRANCE_API_KEY` is needed. An override looks like:

   ```bash
   METEOFRANCE_API_LOCAL_MIRROR_URL=file:///absolute/path/to/a/massif-xml-directory
   ```

   Set explicitly empty (`METEOFRANCE_API_LOCAL_MIRROR_URL=`), or outside
   development, where there is no default, the Météo-France step fails with `CommandError:
   --local-mirror requires settings.METEOFRANCE_API_LOCAL_MIRROR_URL to be
   configured (only available in development).` and the script exits
   non-zero after SLF and ALBINA have been fetched. See
   [`meteofrance-live-ingest.md`](meteofrance-live-ingest.md#offline-testing----local-mirror)
   and
   [`decisions/cloud-sessions-hold-no-provider-credentials.md`](decisions/cloud-sessions-hold-no-provider-credentials.md).

Without the server or the mirrors, use the
[fully-offline alternative](#fully-offline-alternative-no-server-required)
below.

```bash
# In one terminal — keep this running.
uv run python manage.py runserver

# In another terminal.
./bin/bootstrap-dev-db
```

Once complete, open a bulletin page to verify:
`http://localhost:8000/ch-4115/martigny-verbier/2026-04-08/` (the URL the
script prints). The mirrors hold historical data — the Swiss archive covers
April 2026 — so today's date shows nothing; the Météo-France sample is a
separate day and this page does not depend on it.

### Fully-offline alternative (no server required)

Seed the navigable dataset from the factories, which covers the
Martigny-Verbier region for April 2026 plus map-coverage bulletins and is
suitable for most UI work:

```bash
uv run python manage.py loaddata eaws_CH eaws_AT eaws_FR eaws_IT
uv run python manage.py import_resorts --commit
uv run python manage.py seed_test_data --all --commit
```
