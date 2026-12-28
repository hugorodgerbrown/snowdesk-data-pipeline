"""
tests/data_feed/test_client.py — Tests for apps.data_feed.client (SNOW-1197).

The client's three refusals (plain HTTP to a remote host, a refused token,
a refused or malformed page), its walk to the last page, the one token
renewal on a 401, and its pacing and 429 waits — against a stub session, so
nothing leaves the process.
"""

from __future__ import annotations

from typing import Any

import pytest
import requests

from apps.data_feed import client as client_module
from apps.data_feed.client import (
    RATE_LIMIT_DEFAULT_WAIT,
    RATE_LIMIT_MAX_WAIT,
    RATE_LIMIT_RETRIES,
    FeedClient,
    FeedError,
    FeedNotServed,
    check_feed_url,
    v2_url,
)

BASE = "https://prod.example/api/data/v1/"


class _Response:
    """The slice of ``requests.Response`` the client reads."""

    def __init__(
        self, status: int, body: Any, headers: dict[str, str] | None = None
    ) -> None:
        """Hold a status, a JSON body and headers."""
        self.status_code = status
        self._body = body
        self.text = str(body)
        self.headers = headers or {}

    url = "https://prod.example/stub"

    def json(self) -> Any:
        """Return the body, or raise as requests does for a non-JSON one."""
        if isinstance(self._body, ValueError):
            raise self._body
        return self._body


class _Session:
    """A stub session answering from queues, recording every call."""

    def __init__(self, posts: list[_Response], gets: list[_Response]) -> None:
        """Queue the answers to POST (token) and GET (page) calls."""
        self.posts = posts
        self.gets = gets
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def post(self, url: str, **kwargs: Any) -> _Response:
        """Answer a token request."""
        self.calls.append(("POST", url, kwargs))
        return self.posts.pop(0)

    def get(self, url: str, **kwargs: Any) -> _Response:
        """Answer a page request."""
        self.calls.append(("GET", url, kwargs))
        return self.gets.pop(0)


def _token(value: str = "t1") -> _Response:
    """A token endpoint's 200."""
    return _Response(200, {"access_token": value, "token_type": "Bearer"})


def _page(
    results: list, cursor: str | None = None, count: int | None = None
) -> _Response:
    """A feed page's 200."""
    body: dict[str, Any] = {"results": results, "next_cursor": cursor}
    if count is not None:
        body["count"] = count
    return _Response(200, body)


def _client(session: _Session, url: str = BASE) -> FeedClient:
    """A client on the stub session."""
    return FeedClient(url, "id", "secret", session=session)  # type: ignore[arg-type]


class TestFeedUrl:
    """check_feed_url."""

    def test_https_is_normalised(self) -> None:
        """A trailing slash is ensured."""
        assert check_feed_url("https://prod.example/api/data/v1") == BASE

    @pytest.mark.parametrize(
        "url", ["http://localhost:8000/api/data/v1/", "http://127.0.0.1/x/"]
    )
    def test_loopback_http_is_allowed(self, url: str) -> None:
        """A local runserver may be plain HTTP."""
        assert check_feed_url(url).startswith("http://")

    @pytest.mark.parametrize(
        "url", ["http://prod.example/api/data/v1/", "prod.example", ""]
    )
    def test_anything_else_is_refused(self, url: str) -> None:
        """Plain HTTP to a remote host, or no URL at all, is refused."""
        with pytest.raises(FeedError):
            check_feed_url(url)


class TestWalk:
    """FeedClient.pages."""

    def test_walks_to_the_last_page_with_one_token(self) -> None:
        """Two pages, one token request bound to the feed, cursor followed."""
        session = _Session([_token()], [_page([1, 2], "c1", count=3), _page([3])])
        pages = list(
            _client(session).pages("bulletins", since="2026-10-01T00:00:00+00:00")
        )
        assert [p.results for p in pages] == [[1, 2], [3]]
        assert pages[0].count == 3
        assert pages[1].count is None

        token_call, first, second = session.calls
        assert token_call[1] == "https://prod.example/oauth/token/"
        assert token_call[2]["data"] == {
            "grant_type": "client_credentials",
            "scope": "data",
            "resource": BASE,
        }
        assert first[1] == f"{BASE}bulletins/"
        assert first[2]["params"]["since"] == "2026-10-01T00:00:00+00:00"
        assert first[2]["headers"] == {"Authorization": "Bearer t1"}
        assert second[2]["params"]["cursor"] == "c1"

    def test_a_401_renews_the_token_once(self) -> None:
        """An expired token is replaced and the page retried."""
        session = _Session(
            [_token("t1"), _token("t2")], [_Response(401, {}), _page([1])]
        )
        (page,) = _client(session).pages("weather")
        assert page.results == [1]
        assert session.calls[-1][2]["headers"] == {"Authorization": "Bearer t2"}

    def test_a_second_401_raises(self) -> None:
        """A token refused twice is a real refusal."""
        session = _Session(
            [_token(), _token()], [_Response(401, {}), _Response(401, {})]
        )
        with pytest.raises(FeedError, match="401"):
            list(_client(session).pages("weather"))

    def test_a_refused_token_request_raises(self) -> None:
        """Bad credentials stop the walk before any page."""
        session = _Session([_Response(400, {"error": "invalid_client"})], [])
        with pytest.raises(FeedError, match="token request refused"):
            list(_client(session).pages("weather"))

    def test_a_token_response_without_a_token_raises(self) -> None:
        """A 200 that carries no access_token is malformed."""
        session = _Session([_Response(200, {})], [])
        with pytest.raises(FeedError, match="no access_token"):
            list(_client(session).pages("weather"))

    @pytest.mark.parametrize("body", [ValueError("not json"), ["a list"]])
    def test_a_token_body_that_is_not_an_object_raises(self, body: Any) -> None:
        """A 200 whose body is not a JSON object is a FeedError, not a traceback."""
        session = _Session([_Response(200, body)], [])
        with pytest.raises(FeedError):
            list(_client(session).pages("weather"))

    def test_a_page_that_is_not_json_raises(self) -> None:
        """A 200 page whose body does not decode is a FeedError."""
        session = _Session([_token()], [_Response(200, ValueError("html"))])
        with pytest.raises(FeedError, match="did not answer with JSON"):
            list(_client(session).pages("weather"))

    def test_a_page_that_is_not_a_page_raises(self) -> None:
        """A body with no results list is not a feed page."""
        session = _Session([_token()], [_Response(200, {"oops": True})])
        with pytest.raises(FeedError, match="did not answer"):
            list(_client(session).pages("weather"))

    def test_a_server_error_raises(self) -> None:
        """Any other status is reported with its code."""
        session = _Session([_token()], [_Response(500, "boom")])
        with pytest.raises(FeedError, match="500") as raised:
            list(_client(session).pages("weather"))
        assert not isinstance(raised.value, FeedNotServed)

    def test_a_404_is_a_feed_not_served(self) -> None:
        """SNOW-1727: a 404 is a feed the service's release does not serve."""
        session = _Session([_token()], [_Response(404, {"error": "not_found"})])
        with pytest.raises(FeedNotServed, match="404"):
            list(_client(session).pages("snow-stations"))

    def test_network_failures_raise_feed_errors(self) -> None:
        """A connection failure on either request is a FeedError."""

        class _Down(_Session):
            def post(self, url: str, **kwargs: Any) -> _Response:
                raise requests.ConnectionError("down")

        with pytest.raises(FeedError, match="token request"):
            list(_client(_Down([], [])).pages("weather"))

        class _PageDown(_Session):
            def get(self, url: str, **kwargs: Any) -> _Response:
                raise requests.ConnectionError("down")

        with pytest.raises(FeedError, match="GET"):
            list(_client(_PageDown([_token()], [])).pages("weather"))


def _limited(retry_after: str | None = "60") -> _Response:
    """Production's 429."""
    headers = {"Retry-After": retry_after} if retry_after is not None else {}
    return _Response(429, {"error": "rate_limited"}, headers)


class TestRateLimit:
    """Pacing under production's limit, and waiting out a 429 (28 Dec 2026)."""

    @pytest.fixture
    def waits(self, monkeypatch: pytest.MonkeyPatch) -> list[float]:
        """Record every sleep instead of sleeping."""
        waits: list[float] = []
        monkeypatch.setattr(client_module, "sleep", waits.append)
        return waits

    def test_requests_are_spaced_by_the_minimum_interval(
        self, monkeypatch: pytest.MonkeyPatch, waits: list[float]
    ) -> None:
        """The second request waits out what is left of the interval."""
        monkeypatch.setattr(client_module, "MIN_REQUEST_INTERVAL", 0.3)
        monkeypatch.setattr(
            client_module, "monotonic", iter([10.0, 10.1, 10.3]).__next__
        )
        session = _Session([_token()], [_page([1], "c1"), _page([2])])
        assert len(list(_client(session).pages("weather"))) == 2
        assert waits == [pytest.approx(0.2)]

    def test_a_slow_page_is_not_paced_again(
        self, monkeypatch: pytest.MonkeyPatch, waits: list[float]
    ) -> None:
        """A request already later than the interval goes at once."""
        monkeypatch.setattr(client_module, "MIN_REQUEST_INTERVAL", 0.3)
        monkeypatch.setattr(
            client_module, "monotonic", iter([10.0, 11.0, 11.0]).__next__
        )
        session = _Session([_token()], [_page([1], "c1"), _page([2])])
        assert len(list(_client(session).pages("weather"))) == 2
        assert waits == []

    def test_a_429_is_waited_out_and_the_page_asked_for_again(
        self, waits: list[float]
    ) -> None:
        """The client sleeps for Retry-After and the walk carries on."""
        session = _Session([_token()], [_limited("45"), _page([1])])
        pages = list(_client(session).pages("grid-forecasts"))
        assert [p.results for p in pages] == [[1]]
        assert waits == [45]
        assert [call[0] for call in session.calls] == ["POST", "GET", "GET"]

    @pytest.mark.parametrize(
        ("retry_after", "wait"),
        [
            (None, RATE_LIMIT_DEFAULT_WAIT),
            ("soon", RATE_LIMIT_DEFAULT_WAIT),
            ("900", RATE_LIMIT_MAX_WAIT),
        ],
    )
    def test_a_missing_or_wild_retry_after_is_bounded(
        self, waits: list[float], retry_after: str | None, wait: int
    ) -> None:
        """No header or a non-number waits the default; a long one is capped."""
        session = _Session([_token()], [_limited(retry_after), _page([1])])
        list(_client(session).pages("weather"))
        assert waits == [wait]

    def test_a_429_that_outlasts_the_retries_raises(self, waits: list[float]) -> None:
        """After RATE_LIMIT_RETRIES waits, the 429 is a refusal naming its code."""
        session = _Session(
            [_token()], [_limited() for _ in range(RATE_LIMIT_RETRIES + 1)]
        )
        with pytest.raises(FeedError, match="429"):
            list(_client(session).pages("weather"))
        assert len(waits) == RATE_LIMIT_RETRIES


class TestCount:
    """FeedClient.count (SNOW-1706): one one-row page for the feed's count."""

    def test_reads_the_count_from_one_one_row_page(self) -> None:
        """limit=1 and the window go out; the first page's count comes back."""
        session = _Session([_token()], [_page([1], "c1", count=420)])
        count = _client(session).count(
            "weather", day_from="2026-12-06", day_to="2026-12-20"
        )
        assert count == 420
        (_token_call, page_call) = session.calls
        assert page_call[1] == f"{BASE}weather/"
        assert page_call[2]["params"] == {
            "limit": "1",
            "from": "2026-12-06",
            "to": "2026-12-20",
        }

    def test_a_whole_feed_sends_no_window(self) -> None:
        """No days: only limit=1."""
        session = _Session([_token()], [_page([], count=0)])
        assert _client(session).count("locations") == 0
        assert session.calls[1][2]["params"] == {"limit": "1"}

    def test_a_page_without_a_count_is_a_feed_error(self) -> None:
        """A page that carries no count cannot be counted."""
        session = _Session([_token()], [_page([1])])
        with pytest.raises(FeedError, match="carried no count"):
            _client(session).count("locations")


class TestMintedToken:
    """FeedClient with a token from mint_feed_token (SNOW-1254)."""

    def test_a_minted_token_is_sent_without_a_token_request(self) -> None:
        """No call to /oauth/token/; the token goes straight on the page request."""
        session = _Session([], [_page([1])])
        client = FeedClient(BASE, session=session, token="minted")  # type: ignore[arg-type]
        (page,) = client.pages("bulletins")
        assert page.results == [1]
        (call,) = session.calls
        assert call[0] == "GET"
        assert call[2]["headers"] == {"Authorization": "Bearer minted"}

    def test_a_401_on_a_minted_token_says_mint_a_new_one(self) -> None:
        """A minted token cannot be renewed, so the first 401 is final."""
        session = _Session([], [_Response(401, {})])
        client = FeedClient(BASE, session=session, token="old")  # type: ignore[arg-type]
        with pytest.raises(FeedError, match="expired or been revoked"):
            list(client.pages("weather"))
        assert [c[0] for c in session.calls] == ["GET"]

    def test_no_credentials_at_all_is_refused(self) -> None:
        """Neither a token nor a client id and secret."""
        with pytest.raises(FeedError, match="token or a client id"):
            FeedClient(BASE)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://prod.example/api/data/v1/", "https://prod.example/api/data/v2/"),
        ("https://prod.example/api/data/v1", "https://prod.example/api/data/v2/"),
        ("https://prod.example/api/data/v2/", "https://prod.example/api/data/v2/"),
    ],
)
def test_v2_url_reads_v1_as_v2(url: str, expected: str) -> None:
    """SNOW-1272: DATA_FEED_URL names v1; pull_reference_data reads v2 beside it."""
    assert v2_url(url) == expected


def test_v2_url_refuses_a_url_naming_no_version() -> None:
    """A URL that names neither version cannot be guessed at."""
    with pytest.raises(FeedError, match="does not end in"):
        v2_url("https://prod.example/api/")
