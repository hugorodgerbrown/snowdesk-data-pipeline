---
name: web-processes-warm-up-before-serving
description: Warm-up at worker start (apps.core.warm_up, config/wsgi.py) — URL confs and templates loaded before a request; no gunicorn preload
status: current
last-reviewed: 2026-12-21
---

# Web processes warm up before they serve

**Decision.** `config/wsgi.py` calls `apps.core.warm_up.warm_up()` once the
WSGI application exists. Each gunicorn worker therefore loads every URL conf
(the main site's and the host-routed ones in `URLCONFS`) and compiles every
template in the repository's own template dirs as it boots, before it takes a
request. Gunicorn's `--preload` is not used.

**Why.** On Render's starter web service the first request a new worker
served took about 3 s, against 0.25 s for the next one (staging request logs,
20 Dec 2026: the first `/weather/` load after each deploy). A local profile
of a new process put most of it in importing the URL confs, and so every view
module and what they import (the MCP server, the API, rapidfuzz), and the
rest in first template compiles. Caching the weather page's data (PR 2028)
did not touch that cost. The visitor after each deploy or worker restart paid
it, on every page.

**Why not `--preload`.** Preloading would do the work once in the gunicorn
master, but the master would then also run Sentry's start-up and any
database connection opened during import before the fork, and both must not
be shared across forked workers. Warming in each worker costs a second or two
of boot time per worker and keeps the fork safe.

**Consequences.**

- Worker boot is slower by the warm-up (about 1 s locally, a few seconds on
  a starter instance); the "Warm-up:" log line gives the time.
- The warm-up touches no database. A template that does not compile is
  logged and skipped, so it can never stop a worker from starting.
- A new host-routed URL conf joins `URLCONFS`.
