"""
gunicorn.conf.py — gunicorn settings for the web services (production and staging).

Gunicorn reads this file from the working directory on its own, so the
Render start command (``gunicorn config.wsgi``) needs no flag for it.

The web service runs one worker process on a 512 MB instance, and the
process answers four requests at once on threads, which share its memory. A
second process would not fit. Why, and what the code must therefore hold to:
docs/decisions/the-web-worker-serves-several-requests-at-once.md.

A worker that lives for days keeps whatever it has cached or fragmented, so
it is recycled after a set number of requests: the master starts a fresh one
and requests wait on the open socket meanwhile, so none fails. At about
30,000 requests a day (Render's health check alone is one every five
seconds) that is roughly once a day. Why:
docs/decisions/the-web-worker-is-recycled-daily.md.
"""

import logging

logger = logging.getLogger(__name__)

#: Set outright: the default reads WEB_CONCURRENCY, which a host may set.
workers = 1

#: Threads within the worker. Each holds its own database connection, so this
#: is also how many the web service keeps open (docs/deployment.md).
worker_class = "gthread"
threads = 4

#: Seconds an idle connection stays open. Longer than the proxy in front keeps
#: one, so it is the proxy that closes it: the other way round, the proxy can
#: send a request down a connection we are closing, and answer 502.
keepalive = 120

#: Requests a worker serves before the master replaces it.
max_requests = 20_000

#: Up to this many requests added at random, so that, with more than one
#: worker, they are not all recycled at once.
max_requests_jitter = 2_000
