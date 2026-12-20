"""
apps/weather_site/services/json_body.py — weather JSON, encoded once (SNOW-1711).

``hours.json``, ``wind.json`` and ``air.json`` each carry 0.6 to 1 MB of
JSON. Cached as dicts, every request re-encoded and gzipped them, even on
a cache hit: 0.4 to 1.2 s of server time each. This module caches the
gzipped bytes beside the payload, under the payload's own key plus
``BODY_SUFFIX``, so a request only copies bytes out of the cache.

A ``JsonBody`` holds the gzipped bytes and a weak ETag made from the key.
The key already changes whenever the payload's data or shape does, so the
ETag does too; a browser that sends it back gets a 304 and no body. The
ETag is weak because the same entity goes out gzipped or plain.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from django.core.cache import cache
from django.core.serializers.json import DjangoJSONEncoder

logger = logging.getLogger(__name__)

# Appended to a payload's cache key for its encoded body.
BODY_SUFFIX = ":body"

# gzip's level: 6 is the usual trade of size against time.
GZIP_LEVEL = 6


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
    data = payload()
    if data is None:
        return None
    body = encode(key, data)
    cache.set(body_key(key), body, timeout)
    logger.debug("Encoded weather body %s: %d bytes gzipped", key, len(body.gzipped))
    return body
