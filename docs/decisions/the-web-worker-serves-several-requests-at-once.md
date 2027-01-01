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

## What the code must hold to

- **Module-level state is shared between requests.** Fill it through
  `functools.cache` or one assignment of a finished value. Where building it
  twice at once costs memory or leaves something open, hold a lock and look
  again once it is held: `geoip._open_reader` and `docs_corpus._BUILD_LOCK`.
  Per-request state goes in a `ContextVar`, as `apps/weather/icon_sets.py`
  does, and never on a middleware or `ModelAdmin` instance.
- **Every outside call has a timeout.** A sync worker stuck for 30 s was
  killed. A stuck thread is not: gunicorn sees a worker that still answers.
  Four of them stop the site.
- **Each thread holds a database connection** for up to 10 minutes
  (`conn_max_age`). Raise `threads` only after checking the limit
  ([`deployment.md`](../deployment.md#database-connections)).

## Audit, 1 January 2027

Module-level state that requests fill was read in `apps/` and `track/`. Two
places were fixed: the geo reader could be opened twice, and two searches
could each build a 50 MB docs corpus. `regions/names.py`,
`weather_site/services/map_layers.py` and `track/terrain_grid.py` assign
finished values, so the worst case is the same work done twice.

Two outside calls had no timeout: web push (a test alert is sent inside its
request) and SMTP. The rest have one. `backfill_locations` in the locations
admin makes many calls in one request, each with a 30-second limit, so it can
hold one thread for minutes.

## Rolling back

Remove `worker_class` and `threads`.
