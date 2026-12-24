"""
tests/social/fake_graph.py — A stand-in for Meta's Graph API (SNOW-1631).

``FakeGraph`` plays the part of the ``requests.Session`` that
``apps.social.services.meta.MetaClient`` calls: it answers each Graph call
the social briefing makes as Meta would, records every call in order, fails
the steps a test names, and loses the answer to the steps a test names in
``lose`` (Meta does the work; the caller sees a timeout) or ``misreport``
(Meta does the work; the caller sees Meta's rate-limit error). Once the carousel
is published its container reads ``PUBLISHED`` and it appears in the
account's recent media. ``client()`` returns a ``MetaClient`` on it
that never sleeps.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from typing import Any

import requests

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
    ``recent_media``, ``photo``, ``feed``, ``fb_permalink``, ``debug_token``.
    """

    fail: set[str] = field(default_factory=set)
    lose: set[str] = field(default_factory=set)
    misreport: set[str] = field(default_factory=set)
    caption: str = ""
    published_at: datetime.datetime | None = None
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
        if method == "GET" and path == f"{IG_USER_ID}/media":
            return "recent_media"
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
            code = "PUBLISHED" if self.published_at else self.status_codes[index]
            return {"id": "carousel-1", "status_code": code}
        if step == "recent_media":
            return {"data": self._recent_media()}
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

    def _recent_media(self) -> list[dict[str, Any]]:
        """Return the account's latest media, newest first, as Meta would."""
        older = {
            "id": "media-0",
            "caption": self.caption,
            "media_type": "CAROUSEL_ALBUM",
            "timestamp": "2020-01-01T07:15:00+0000",
        }
        if not self.published_at:
            return [older]
        live = {
            "id": "media-1",
            "caption": self.caption,
            "media_type": "CAROUSEL_ALBUM",
            "timestamp": self.published_at.strftime("%Y-%m-%dT%H:%M:%S+0000"),
        }
        return [live, older]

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
        if step == "carousel":
            self.caption = str(params.get("caption", ""))
        if step == "publish":
            if self.published_at:
                return FakeResponse(
                    {"error": {"message": "already published", "code": 9007}}, 400
                )
            self.published_at = datetime.datetime.now(datetime.UTC)
        if step in self.lose:
            self.lose.discard(step)
            raise requests.ReadTimeout(f"{step}: read timed out")
        if step in self.misreport:
            return FakeResponse(
                {
                    "error": {
                        "message": "Application request limit reached",
                        "code": 4,
                        "error_subcode": 2207051,
                        "fbtrace_id": "Abc123",
                    }
                },
                403,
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
