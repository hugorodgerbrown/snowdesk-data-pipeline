"""
tests/weather_site/test_json_body.py — the weather JSON, encoded once (SNOW-1711).

``cached_body`` encodes a payload to compact, gzipped JSON once per key and
hands the same bytes back after; its weak ETag follows the key; a payload
of None gives no body and caches nothing.
"""

from __future__ import annotations

import gzip
import json
from typing import Any

import pytest
from django.core.cache import cache

from apps.weather_site.services.json_body import (
    JsonBody,
    body_key,
    cached_body,
    encode,
    etag_for,
)


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    """Start each test with an empty cache."""
    cache.clear()


def test_encode_round_trips_through_gzip() -> None:
    """The bytes are compact JSON, gzipped, and the same each time."""
    payload = {"run": "2026-12-10", "points": [[8.5, 46.5]]}
    body = encode("k:1", payload)
    assert json.loads(gzip.decompress(body.gzipped)) == payload
    assert body.plain() == b'{"run":"2026-12-10","points":[[8.5,46.5]]}'
    assert encode("k:1", payload).gzipped == body.gzipped


def test_the_etag_is_weak_and_follows_the_key() -> None:
    """A different key, a different ETag; the same key, the same."""
    assert etag_for("k:1").startswith('W/"')
    assert etag_for("k:1") == etag_for("k:1")
    assert etag_for("k:1") != etag_for("k:2")


def test_the_body_is_built_once_and_reused() -> None:
    """The payload is asked for once; the second call reads the cache."""
    calls: list[int] = []

    def payload() -> dict[str, Any]:
        calls.append(1)
        return {"n": len(calls)}

    first = cached_body("k:1", payload, 60)
    second = cached_body("k:1", payload, 60)
    assert isinstance(first, JsonBody)
    assert second == first
    assert calls == [1]
    assert cache.get(body_key("k:1")) == first


def test_no_payload_no_body() -> None:
    """A payload of None gives None and caches nothing."""
    assert cached_body("k:1", lambda: None, 60) is None
    assert cache.get(body_key("k:1")) is None
