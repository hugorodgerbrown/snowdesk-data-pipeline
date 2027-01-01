"""
apps/core/json_body.py — a JSON answer, encoded once and served as bytes.

SNOW-1711, for the weather page: ``hours.json``, ``wind.json`` and
``air.json`` each carry 0.6 to 1 MB of JSON. Cached as dicts, every request
re-encoded and gzipped them, even on a cache hit: 0.4 to 1.2 s of server
time each. ``cached_body`` caches the gzipped bytes beside the payload,
under the payload's own key plus ``BODY_SUFFIX``, so a request only copies
bytes out of the cache. Moved here from ``apps/weather_site`` by SNOW-1787,
whose stored map feeds (``apps/map/services/feed_bodies.py``) encode and
answer the same way.

A ``JsonBody`` holds the gzipped bytes and a weak ETag made from a key that
changes whenever the payload's data or shape does, so a browser that sends
it back gets a 304 and no body (``body_response``). The ETag is weak because
the same entity goes out gzipped or plain.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.core.cache import cache
from django.core.serializers.json import DjangoJSONEncoder
from django.http import HttpRequest, HttpResponse
from django.utils.cache import patch_vary_headers

logger = logging.getLogger(__name__)

# Appended to a payload's cache key for its encoded body.
BODY_SUFFIX = ":body"

# gzip's level: 6 is the usual trade of size against time.
GZIP_LEVEL = 6

# A client that accepts gzip, as django.middleware.gzip reads the header.
_ACCEPTS_GZIP = re.compile(r"\bgzip\b")


# One body is built at a time in a process: the payloads take tens of megabytes
# as Python objects, and the web service has four threads in 512 (SNOW-1790).
_BUILD_LOCK = threading.RLock()


@dataclass(frozen=True)
class JsonBody:
    """One payload, encoded as compact JSON and gzipped, with its ETag."""

    gzipped: bytes
    etag: str

    def plain(self) -> bytes:
        """Return the JSON bytes, for a client that does not accept gzip."""
        return gzip.decompress(self.gzipped)


def body_key(key: str) -> str:
    """Return the cache key of the body encoded from the payload under ``key``."""
    return key + BODY_SUFFIX


def etag_for(key: str) -> str:
    """Return the weak ETag for the payload under ``key``.

    Args:
        key: The payload's cache key.

    Returns:
        ``W/"<20 hex digits>"``, from a SHA-256 of the key.

    """
    digest = hashlib.sha256(key.encode()).hexdigest()[:20]
    return f'W/"{digest}"'


def encode(key: str, payload: dict[str, Any]) -> JsonBody:
    """Return ``payload`` as a ``JsonBody`` for the cache key ``key``.

    Args:
        key: The payload's cache key, for the ETag.
        payload: The payload.

    Returns:
        The body: compact JSON, gzipped with a fixed mtime so the same
        payload gives the same bytes.

    """
    raw = json.dumps(payload, cls=DjangoJSONEncoder, separators=(",", ":")).encode()
    gzipped = gzip.compress(raw, compresslevel=GZIP_LEVEL, mtime=0)
    return JsonBody(gzipped=gzipped, etag=etag_for(key))


def cached_body(
    key: str, payload: Callable[[], dict[str, Any] | None], timeout: int
) -> JsonBody | None:
    """Return the body for the payload under ``key``, encoding it once.

    Args:
        key: The payload's cache key.
        payload: Returns the payload (from its own cache or built), or None.
        timeout: How long to keep the body, in seconds.

    Returns:
        The body, from the cache when it was encoded before; None when
        ``payload`` returns None.

    """
    hit = cache.get(body_key(key))
    if isinstance(hit, JsonBody):
        return hit
    waited = not _BUILD_LOCK.acquire(blocking=False)
    if waited:
        _BUILD_LOCK.acquire()
    try:
        if waited:
            # The request it waited for may have built this very body.
            hit = cache.get(body_key(key))
            if isinstance(hit, JsonBody):
                return hit
        data = payload()
        if data is None:
            return None
        body = encode(key, data)
        cache.set(body_key(key), body, timeout)
    finally:
        _BUILD_LOCK.release()
    logger.debug("Encoded body %s: %d bytes gzipped", key, len(body.gzipped))
    return body


def body_response(request: HttpRequest, body: JsonBody) -> HttpResponse:
    """Answer a request with an encoded body.

    Sends the gzipped bytes as they are to a client that accepts gzip, and
    plain JSON otherwise, with the ETag and ``Vary: Accept-Encoding``. A
    request whose ``If-None-Match`` holds the ETag, weak or strong, gets a
    304 and no body. The caller sets ``Cache-Control``.

    Args:
        request: The incoming request.
        body: The encoded body.

    Returns:
        The response.

    """
    if body.etag.removeprefix("W/") in request.headers.get("If-None-Match", ""):
        response = HttpResponse(status=304)
    elif _ACCEPTS_GZIP.search(request.headers.get("Accept-Encoding", "")):
        response = HttpResponse(body.gzipped, content_type="application/json")
        response["Content-Encoding"] = "gzip"
    else:
        response = HttpResponse(body.plain(), content_type="application/json")
    response["ETag"] = body.etag
    patch_vary_headers(response, ("Accept-Encoding",))
    return response
