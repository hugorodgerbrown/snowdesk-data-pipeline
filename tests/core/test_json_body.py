"""
tests/core/test_json_body.py — a JSON answer, encoded once (SNOW-1711).

``cached_body`` encodes a payload to compact, gzipped JSON once per key and
hands the same bytes back after; its weak ETag follows the key; a payload
of None gives no body and caches nothing.
"""

from __future__ import annotations

import gzip
import json
from typing import Any
from unittest import mock

import pytest
from django.core.cache import cache
from django.test import RequestFactory

from apps.core import json_body
from apps.core.json_body import (
    JsonBody,
    body_key,
    body_response,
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


def test_a_request_that_waited_uses_what_the_other_built(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Requests arriving together build one body, not one each (SNOW-1790)."""
    other = encode("k:1", {"n": 1})
    held = mock.Mock()

    def acquire(blocking: bool = True) -> bool:
        """Be held at first; by the time it is free the body is cached."""
        if blocking:
            cache.set(body_key("k:1"), other, 60)
        return blocking

    held.acquire.side_effect = acquire
    monkeypatch.setattr(json_body, "_BUILD_LOCK", held)
    assert cached_body("k:1", lambda: pytest.fail("built again"), 60) == other
    held.release.assert_called_once_with()


def test_no_payload_no_body() -> None:
    """A payload of None gives None and caches nothing."""
    assert cached_body("k:1", lambda: None, 60) is None
    assert cache.get(body_key("k:1")) is None


def test_a_strong_or_weak_copy_of_the_etag_is_a_304() -> None:
    """A proxy may drop the W/; any other ETag gets the body."""
    body = encode("k:1", {"n": 1})
    strong = body.etag.removeprefix("W/")
    for held, status in ((body.etag, 304), (strong, 304), ('"other"', 200)):
        request = RequestFactory().get("/", headers={"if-none-match": held})
        response = body_response(request, body)
        assert response.status_code == status
        assert response["ETag"] == body.etag
        assert response["Vary"] == "Accept-Encoding"


def test_plain_json_goes_to_a_client_that_takes_no_gzip() -> None:
    """Gzipped bytes only where the client accepts them."""
    body = encode("k:1", {"n": 1})
    plain = body_response(RequestFactory().get("/"), body)
    assert plain.content == b'{"n":1}'
    assert "Content-Encoding" not in plain
    zipped = body_response(
        RequestFactory().get("/", headers={"accept-encoding": "br, gzip"}), body
    )
    assert zipped.content == body.gzipped
    assert zipped["Content-Encoding"] == "gzip"
