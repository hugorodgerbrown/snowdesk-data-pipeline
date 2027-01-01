---
name: the-web-worker-serves-several-requests-at-once
description: Gunicorn gthread, one worker, four threads in 512 MB — not more processes; thread-safe module state, timeouts, connections
status: current
last-reviewed: 2027-01-01
---

# The web worker serves several requests at once

SNOW-1790.

## Decision

**The web service runs one gunicorn process with four threads**
(`gunicorn.conf.py`: `workers = 1`, `worker_class = "gthread"`,
`threads = 4`), so a quick page does not wait for a slow one to finish.

## Why

One sync worker answered one request at a time. On staging, with two requests
for the slowest answer (`/api/ski-network.geojson?overview=1`, 0.9 s) always
in flight, the health check took 911 ms at the median and 1,246 ms at the 95th
percentile, against 37 ms when idle.

## Why threads, not a second process

The process uses up to 437 MB of its 512 MB. Threads share that memory; a
second process would need its own. `workers` is set outright because
gunicorn's default reads `WEB_CONCURRENCY`, which a host may set.

## What it does not do

It makes no page faster. Two requests that both need the processor share it. A
single long call into C, such as encoding one large answer as JSON, holds
Python's lock until it returns.

So the threads alone were not enough: with that same answer in flight, the
health check's 95th percentile was still 799 ms. The two whole-country ski
overviews were decoded, encoded and compressed again on every request, about a
second of processor time each. They are now kept as the bytes a request sends
(`network_overview`, `tour_overview`, through `cached_body` in
`apps/core/json_body.py`). **Keep an answer of a megabyte or more encoded.**

## What the code must hold to

- **Module-level state is shared between requests.** Fill it through
  `functools.cache` or one assignment of a finished value. Where building it
  twice at once costs memory or leaves something open, hold a lock and look
  again once it is held: `geoip._open_reader` and `docs_corpus._BUILD_LOCK`.
  Per-request state goes in a `ContextVar`, as `apps/weather/icon_sets.py`
  does, and never on a middleware or `ModelAdmin` instance.
- **Every outside call has a timeout.** A sync worker stuck for 30 s was
  killed. A stuck thread is not: gunicorn sees a worker that still answers.
  Four of them stop the site until Render's health check on `/livez` fails
  and restarts it. A database lock is such a wait too, and has no limit: keep
  a transaction that locks rows short, in the scheduler and the task worker
  as well.
- **Count with one statement.** Reading a number, adding to it and writing it
  back loses a count when two requests do it at once. Django's database cache
  does that in `incr`, which the rate limits use, so production's cache is
  `apps.core.database_cache.CountingDatabaseCache`.
- **Each thread holds a database connection** (`conn_max_age`). Raise `threads`
  only after checking the limit
  ([`deployment.md`](../deployment.md#database-connections)).

## Audit, 1 January 2027

Module-level state that requests fill was read in `apps/` and `track/`.

- Fixed: the geo reader could be opened several times, and requests arriving
  together could each build a docs corpus, a map feed or a weather map layer,
  in a process with about 75 MB to spare. Each is now built by one thread
  while the others wait.
- Fixed: rate limits lost counts, as above. The same `incr` also cut an hourly
  count's life to 5 minutes, before this change as well.
- Left: `regions/names.py` and `track/terrain_grid.py` assign finished, small
  values, so the worst case is the same work done twice.
- Accepted: Django writes a whole session at once, so two requests that change
  one person's session at the same moment keep only the later change. The
  places that matter most are share and upload claims opened in two tabs at
  once; opening the link again recovers them.

Two outside calls had no timeout: web push (a test alert is sent inside its
request) and SMTP. The rest have one. `backfill_locations` in the locations
admin takes up to three locations in one request, each call with a 30-second
limit, so it can hold one thread for a minute or two.

## Idle connections

The sync worker closed every connection. This one keeps them open, and
`keepalive = 120` keeps them longer than the proxy in front should, so the
proxy never sends a request down a connection that is closing.

## Rolling back

Remove `worker_class` and `threads`.
