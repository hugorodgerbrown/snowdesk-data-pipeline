---
name: the-web-worker-is-recycled-daily
description: Web worker recycled daily (gunicorn.conf.py max_requests); MCP resources/list reads slim public_listing/ops_listing
status: current
last-reviewed: 2027-01-01
---

# The web worker is recycled daily, and connecting to MCP builds no docs corpus

**Decision.** Two changes keep the website's one gunicorn worker inside its
512 MB:

1. `gunicorn.conf.py` sets `max_requests = 20_000` (with 2,000 of jitter).
   The worker is replaced about once a day.
2. `resources/list` on both MCP servers reads a slim listing
   (`docs_corpus.public_listing` / `ops_listing`): each doc's id, title
   and description, read from frontmatter, headings and the help page,
   with nothing rendered and nothing indexed. The full corpus
   (`public_corpus` / `ops_corpus`) is built only when a tool searches or
   reads a doc, or a client reads a `docs://` resource.

**Why.** The website was killed for running out of memory at 06:36 UTC on
23, 24 and 25 December 2026, about 10 s down each time. At rest the worker
sat at about 460 MB of 512 MB, up from about 350 MB in late November. Every
Claude session that connects to the MCP servers sends `resources/list`,
and the corpus was built to answer it: about 50 MB that the process kept
for good (locally: 25 MB to render and hold the public docs, 8 MB more for
the ops docs, 21 MB for the search index). The daily feature-map routine is
the first session of the morning, so its connection tipped the worker over.
With the slim listing, listing both servers' resources adds about 3 MB.

**Why recycle as well.** The corpus was the last 50 MB, but memory at rest
had crept up by about 100 MB in a month. A worker that is replaced daily
cannot accumulate that, whatever the cause. A recycle costs a worker boot
(the warm-up in
[`web-processes-warm-up-before-serving.md`](web-processes-warm-up-before-serving.md),
a few seconds); requests wait on the master's socket meanwhile, so none
fails, unlike an out-of-memory kill, which restarts the whole instance.

**Not chosen.** A larger Render plan (2 GB) would remove the limit without
code, at a higher monthly cost. It remains the next step if memory at rest
climbs past about 450 MB again.

**Since SNOW-1790** the worker answers four requests at once on threads
([`the-web-worker-serves-several-requests-at-once.md`](the-web-worker-serves-several-requests-at-once.md)).
It is still one process, recycled the same way. Its memory peaked at 437 MB
before that change; the limit to act on is 480 MB.

**Consequences.**

- A search or doc read after a recycle pays the corpus build again (about
  a second).
- The slim listing and the corpus must agree; `TestListings` in
  `tests/mcp_server/test_docs_corpus.py` checks that they list the same
  docs with the same titles and descriptions.
