"""
tests/social/fake_graph.py — A stand-in for Meta's Graph API (SNOW-1631).

``FakeGraph`` plays the part of the ``requests.Session`` that
``apps.social.services.meta.MetaClient`` calls: it answers each Graph call
the social briefing makes as Meta would, records every call in order, and
fails the steps a test names. ``client()`` returns a ``MetaClient`` on it
that never sleeps.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from apps.social.services.meta import MetaClient

IG_USER_ID = "17841400000000000"
PAGE_ID = "100000000000000"
TOKEN = "page-token"
VERSION = "v26.0"
PREFIX = f"https://graph.facebook.com/{VERSION}/"

IG_PERMALINK = "https://www.instagram.com/p/SNOWDESK/"
FB_PERMALINK = "https://www.facebook.com/snowdesk/posts/1"


class FakeResponse:
    """A response with a status and a JSON body."""

    def __init__(self, body: Any, status_code: int = 200) -> None:
        """Hold the body and status."""
        self._body = body
        self.status_code = status_code

    def json(self) -> Any:
        """Return the body, or raise as requests does for non-JSON."""
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


@dataclass
class Call:
    """One Graph call: the step it was, its method, path and parameters."""

    step: str
    method: str
    path: str
    params: dict[str, Any]


@dataclass
class FakeGraph:
    """Answers the Graph calls the briefing makes; fails the named steps.

    Steps: ``child``, ``carousel``, ``status``, ``publish``, ``ig_permalink``,
    ``photo``, ``feed``, ``fb_permalink``, ``debug_token``.
    """

    fail: set[str] = field(default_factory=set)
    status_codes: list[str] = field(default_factory=lambda: ["FINISHED"])
    debug_data: dict[str, Any] = field(
        default_factory=lambda: {"is_valid": True, "expires_at": 0}
    )
    calls: list[Call] = field(default_factory=list)

    def steps(self) -> list[str]:
        """Return the step of each call, in order."""
        return [call.step for call in self.calls]

    def _step(self, method: str, path: str, params: dict[str, Any]) -> str:
        """Name the step a call is."""
        if method == "POST" and path == f"{IG_USER_ID}/media":
            return "carousel" if params.get("media_type") == "CAROUSEL" else "child"
        posts = {
            f"{IG_USER_ID}/media_publish": "publish",
            f"{PAGE_ID}/photos": "photo",
            f"{PAGE_ID}/feed": "feed",
        }
        if method == "POST" and path in posts:
            return posts[path]
        if path == "debug_token":
            return "debug_token"
        reads = {
            "status_code": "status",
            "permalink": "ig_permalink",
            "permalink_url": "fb_permalink",
        }
        fields = params.get("fields")
        if method == "GET" and fields in reads:
            return reads[fields]
        raise AssertionError(f"unexpected Graph call {method} {path} {params}")

    def _answer(self, step: str) -> dict[str, Any]:
        """Return what Meta would answer to ``step``."""
        count = sum(1 for call in self.calls if call.step == step)
        if step == "status":
            index = min(count - 1, len(self.status_codes) - 1)
            return {"id": "carousel-1", "status_code": self.status_codes[index]}
        answers: dict[str, dict[str, Any]] = {
            "child": {"id": f"child-{count}"},
            "carousel": {"id": "carousel-1"},
            "publish": {"id": "media-1"},
            "ig_permalink": {"id": "media-1", "permalink": IG_PERMALINK},
            "photo": {"id": f"photo-{count}"},
            "feed": {"id": "page-post-1"},
            "fb_permalink": {"id": "page-post-1", "permalink_url": FB_PERMALINK},
        }
        return answers.get(step, {"data": self.debug_data})

    def _handle(
        self,
        method: str,
        url: str,
        params: dict[str, Any],
        headers: dict[str, str],
    ) -> FakeResponse:
        """Record and answer one call; the token must be in the header only."""
        assert url.startswith(PREFIX), url
        assert headers.get("Authorization") == f"Bearer {TOKEN}"
        assert "access_token" not in params
        path = url.removeprefix(PREFIX)
        rest = dict(params)
        step = self._step(method, path, rest)
        self.calls.append(Call(step, method, path, rest))
        if step in self.fail:
            return FakeResponse(
                {"error": {"message": f"{step} refused", "code": 100}}, 400
            )
        return FakeResponse(self._answer(step))

    def get(
        self,
        url: str,
        params: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> FakeResponse:
        """Answer a GET."""
        return self._handle("GET", url, params, headers)

    def post(
        self,
        url: str,
        data: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> FakeResponse:
        """Answer a POST."""
        return self._handle("POST", url, data, headers)

    def client(self) -> MetaClient:
        """Return a MetaClient that calls this fake and never sleeps."""
        return MetaClient(TOKEN, VERSION, session=self, sleep=lambda _s: None)
