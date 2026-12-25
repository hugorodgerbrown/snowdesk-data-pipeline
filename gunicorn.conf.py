"""
gunicorn.conf.py — gunicorn settings for the web services (production and staging).

Gunicorn reads this file from the working directory on its own, so the
Render start command (``gunicorn config.wsgi``) needs no flag for it.

The web service runs one sync worker on a 512 MB instance. A worker that
lives for days keeps whatever it has cached or fragmented, so it is
recycled after a set number of requests: the master starts a fresh one and
requests wait on the open socket meanwhile, so none fails. At about 30,000
requests a day (Render's health check alone is one every five seconds) that
is roughly once a day. Why:
docs/decisions/the-web-worker-is-recycled-daily.md.
"""

import logging

logger = logging.getLogger(__name__)

#: Requests a worker serves before the master replaces it.
max_requests = 20_000

#: Up to this many requests added at random, so that, with more than one
#: worker, they are not all recycled at once.
max_requests_jitter = 2_000
