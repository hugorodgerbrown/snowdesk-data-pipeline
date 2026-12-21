---
name: suunto-workouts-arrive-by-webhook-with-a-daily-catch-up
description: Suunto workout import — WORKOUT_CREATED webhook, daily catch-up, Import old trips, workout_line, SuuntoImportedWorkout ledger
status: current
last-reviewed: 2026-12-21
---

# Suunto workouts arrive by webhook, with a daily catch-up

## Decision

A reader with Suunto connected and "Import new trips" on ("Bring in my
tours" until SNOW-1670) gets each snow workout their watch records as a
recorded trip of its own (SNOW-1652). Older workouts come in only when the
reader chooses them (SNOW-1670).

- **Two ways in, one task.** Suunto POSTs a `WORKOUT_CREATED`
  notification to `/suunto/webhook/` (`suunto:webhook`). The view checks
  `X-HMAC-SHA256-Signature`, the lower-case hex HMAC-SHA256 of the raw
  body keyed by `SUUNTO_NOTIFICATION_SECRET`, in constant time; a bad
  signature is a 401, anything else a 200, so Suunto never retries a
  notification we chose to drop. Before the body is read, a declared
  body over 16 KiB is a 413 and more than 120 posts a minute from one IP
  a 429 (`django-ratelimit`). `handle_notification` finds the
  connection by its Suunto username and enqueues
  `import_suunto_workout` when the workout is wanted. Once a day at 06:30
  UTC, `import_suunto_workouts --commit` lists each enabled connection's
  last week of workouts (`GET /v3/workouts`) and enqueues the same task
  through `enqueue_each` for each one the ledger lacks.
- **Wanted** means the switch is on, the activity id is in
  `SUUNTO_WORKOUT_ACTIVITY_IDS` (ski touring, splitboarding, snowshoeing,
  backcountry and downhill skiing; default from
  `apps/suunto/activities.py`), it started on or after `import_since`
  (set when the switch turns on, so turning it on never back-fills a
  season) and the `suunto_workout_import` flag is on for the reader.
- **The task** re-checks all of that, waits its turn at Suunto
  (`wait_for_slot`, `back_off` on a 429 or an outage), downloads the FIT
  (`GET /v3/workouts/{key}/fit`) under the same token rules as Send to
  Suunto (`with_fresh_token`), parses it with `parse_fit` (the
  `fitdecode` package) into the `ParsedRoute` a GPX upload gives, and
  calls `create_tour`: the timed-upload path, so naming, regions, pace and
  the terrain walk come with it.
- **A third way in: chosen by the reader (SNOW-1670).** "Import old
  trips" (`suunto:older`, linked from Settings → Connected devices with
  the switch on or off) lists twelve months of the reader's snow
  workouts at a time from `GET /v3/workouts` (`older_workouts`), newest
  first, with "Show older" (`suunto:older_page`) paging back to
  `OLDER_FLOOR` (1 Jan 2010). Each tick box carries the workout key
  signed for that reader (`TimestampSigner`, a day's life), so the post
  (`suunto:older_import`) can only name workouts the page listed. The
  same task runs with `chosen=True` (`queue_chosen`): it skips the switch
  and `import_since`, which exist to keep the automatic ways in from
  back-filling, and nothing else.
- **A route to look at before choosing (SNOW-1717).** Each row's chevron
  opens that workout's route on a map (`suunto:older_route`), naming the
  workout by the tick box's signed value. `workout_line` downloads the FIT
  on the request path, draws its climbs and descents
  (`build_track_render`, with no slope record) and keeps the drawing, or
  "no track", in the cache for a day per reader and workout. It writes no
  ledger row.
- **A ledger, not a Trip column.** `SuuntoImportedWorkout` holds one row
  per (user, workout key), pointing at the trip it became. It is written
  in `create_tour`'s `after_create`, inside the trip's own transaction.
- **A separate flag.** `suunto_workout_import` gates the switch and the
  task; `suunto_route_sync` still gates the Suunto row and Send to Suunto.
- **Never joined automatically.** A workout always arrives as its own
  trip. The recorded trip's menu offers "Add to <planned trip>" when a
  planned trip with no recording shares its day; that folds the recording
  in and moves the ledger row.

## Why

**Why a webhook and a catch-up.** The webhook is what makes a trip appear
minutes after the watch syncs, which is the point of the feature. But a
webhook can be missed: a deploy, an outage on either side, a secret
rotated on one side first. Suunto does not promise retries we can rely
on. A daily listing over a week's window bounds the cost of a missed
notification to a day, and the same task does both, so there is one path
to test. Polling alone would cost a listing per reader per poll and still
lag.

**Why answer 200 to what we drop.** Suunto sends every workout of every
connected reader, most of them runs and rides. Answering an error would
invite retries of things we never want. Only a forged signature earns a
401. The handler does no network work, so it answers inside Suunto's
two-second budget.

**Why a ledger rather than a column on Trip.** A deleted trip must stay
deleted: the catch-up would otherwise bring it back the next morning. A
column dies with its row; the ledger row survives with a null trip. It
also keeps a third party's identifier off the core Trip model, as
`apps/suunto` keeps the tokens to itself
([why](suunto-tokens-are-stored-encrypted-in-their-own-app.md)). Claiming
it inside the trip's transaction means a concurrent duplicate (webhook and
catch-up racing) fails on the unique constraint and leaves no trip, and a
crash leaves no claim, so the catch-up tries again. A FIT with no
positioned records is claimed with no trip, so it is not fetched daily.

**Why a chosen workout may replace a deleted trip's row.** The ledger row
with a null trip is there so the webhook and the catch-up do not undo a
deletion behind the reader's back. A reader ticking that workout in
"Import old trips" is the opposite case: they asked for it. So a chosen
import's gate asks only whether the workout is in as a trip that still
exists (`has_live_import`), and `_write_tour` deletes the null-trip row
inside the tour's transaction before claiming, so the unique key still
holds and a crash leaves the old row. A row claimed as "not a track" is
tickable too; choosing it re-downloads the FIT, finds no track, and
leaves the row as it was.

**Why signed keys on the tick boxes.** The post must not become a way to
import any workout key at all: the list is where the snow-sport filter
and the reader's own account were checked. Signing each key with a salt
holding the reader's pk carries that check to the post without a second
call to Suunto.

**Why a look downloads the FIT there and then.** Suunto's list carries no
geometry, so a route costs one download, and only for a row the reader
opens. They are waiting for it, so it takes no turn at `wait_for_slot`; the
rate limit (20 a minute) and the cache bound the calls instead. It respects
an open breaker, and opens it on a 429, which is Suunto speaking to every
caller, but not on an outage: one reader's failed look must not stop
everyone's imports. Nothing is cached on a failure, so the next tap tries
again. The map has no slope colours, because sampling the terrain takes
seconds to minutes; the trip gets them once it is imported.

**Why a separate flag.** The import writes trips into a reader's account
without asking. It should open later and more carefully than sending a
route, and be switchable off on its own if it misbehaves.

**Why one connection per Suunto username.** The webhook names the Suunto
username, not our user. Two accounts linked to one Suunto account would
make the notification ambiguous, so connecting deletes any other user's
connection with the same username, and a partial unique constraint holds
it (migration `0002_workout_import` keeps the most recently updated of
any duplicates, since a reconnect updates its row in place). A token
refresh never moves a username: if Suunto reports one another connection
holds, the refresh keeps the old name, logs a warning and still saves the
new tokens.

## Consequences

- Operators set `SUUNTO_NOTIFICATION_SECRET` on staging and production and
  enter the notification URL (`https://<host>/suunto/webhook/`) and the
  same secret in the Suunto partner profile. Without the secret every
  notification is a 401 and only the daily catch-up brings workouts in.
- `SUUNTO_WORKOUT_ACTIVITY_IDS` defaults to the five ids read off
  Suunto's Activities list (12 Dec 2026): ski touring 31, splitboarding
  110, snowshoeing 65, backcountry skiing 107, downhill skiing 13. Set the
  key only to override them.
- Staging has no task worker (`ImmediateBackend` runs a task inline), so
  there the webhook runs the import on a daemon thread
  (`queue_import`, `SUUNTO_WEBHOOK_DEFERS_INLINE_TASKS`) and still answers
  within Suunto's 2 s budget. Production enqueues for `db_worker`.
- A FIT that is readable but holds no track (`FITNoTrackError`) is claimed
  with no trip; an unreadable one (truncated, bad CRC) is left unclaimed,
  so the catch-up fetches it again within its window.
- A reader at the trips cap gets no trip and no ledger row. Because
  nothing is claimed, each daily catch-up lists the workout again and
  re-runs the task (downloading the FIT each time) for as long as it sits
  inside the 7-day window; once it is older than that it is never
  imported. Freeing a slot within the week brings it in on the next run.
- The scheduled job is held off by the `schedule_import_suunto_workouts`
  switch, as every scheduled job is.
- "Import old trips" sits behind the same two flags as the switch; no
  flag of its own (Hugo, 13 Dec 2026). One post queues at most 50
  workouts; where tasks run inline (staging) they run on one daemon
  thread, so the reader's request does not download every FIT first.
  Pacing is the task's own `wait_for_slot`.
