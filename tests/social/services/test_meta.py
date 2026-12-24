"""
tests/social/services/test_meta.py — The Graph API client (SNOW-1631).

Covers ``apps/social/services/meta.py`` against ``FakeGraph`` and a few
hand-made responses: the token sent only as an ``Authorization: Bearer``
header, each call's path and parameters, the carousel status
poll and its bound, a ``PUBLISHED`` container and finding the carousel it
became, every way a call can fail turning into ``MetaError``,
and the settings checks.
"""

from __future__ import annotations

import datetime
import json
from typing import Any

import pytest
import requests
from django.utils import timezone
from pytest_django.fixtures import Settings

from apps.social.services import meta
from apps.social.services.meta import (
    MetaClient,
    MetaError,
    MetaNotConfigured,
    missing_settings,
    require_settings,
)
from tests.social.fake_graph import (
    IG_PERMALINK,
    IG_USER_ID,
    PAGE_ID,
    TOKEN,
    FakeGraph,
    FakeResponse,
)


class _Session:
    """A session that answers every call with one response, or raises."""

    def __init__(self, response: Any) -> None:
        """Hold the response (or exception)."""
        self.response = response

    def get(
        self,
        url: str,
        params: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> Any:
        """Answer or raise."""
        if isinstance(self.response, Exception):
            raise self.response
        return self.response

    def post(
        self,
        url: str,
        data: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> Any:
        """Answer or raise."""
        return self.get(url, data, headers, timeout)


def _client(response: Any) -> MetaClient:
    """Return a client whose every call gets ``response``."""
    return MetaClient(TOKEN, "v26.0", session=_Session(response))


class _Recorder:
    """A session that keeps each call's parameters and headers."""

    def __init__(self) -> None:
        """Start with no calls."""
        self.seen: list[tuple[dict[str, Any], dict[str, str]]] = []

    def get(
        self,
        url: str,
        params: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> FakeResponse:
        """Record and answer with an id."""
        self.seen.append((params, headers))
        return FakeResponse({"id": "x", "permalink": "p", "data": {"is_valid": True}})

    def post(
        self,
        url: str,
        data: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> FakeResponse:
        """Record and answer with an id."""
        return self.get(url, data, headers, timeout)


class TestToken:
    """The token goes in the Authorization header, never a parameter."""

    def test_get_and_post_send_a_bearer_header(self) -> None:
        """No access_token in the query or the form body."""
        session = _Recorder()
        client = MetaClient(TOKEN, "v26.0", session=session)
        client.media_permalink("m1")
        client.publish_media(IG_USER_ID, "c1")
        for params, headers in session.seen:
            assert headers == {"Authorization": f"Bearer {TOKEN}"}
            assert "access_token" not in params
            assert TOKEN not in params.values()

    def test_debug_token_keeps_input_token(self) -> None:
        """The token inspected is a parameter; the caller's is the header."""
        session = _Recorder()
        MetaClient(TOKEN, "v26.0", session=session).debug_token()
        params, headers = session.seen[0]
        assert params == {"input_token": TOKEN}
        assert headers == {"Authorization": f"Bearer {TOKEN}"}


class TestRecovery:
    """A PUBLISHED container, and finding the carousel it became."""

    SINCE = datetime.datetime(2026, 12, 6, 6, 0, tzinfo=datetime.UTC)

    def test_wait_returns_published_rather_than_failing(self) -> None:
        """PUBLISHED is a status of its own, not an error."""
        graph = FakeGraph(published_at=timezone.now())
        assert graph.client().wait_until_finished("carousel-1") == "PUBLISHED"

    def test_wait_returns_finished(self) -> None:
        """FINISHED: ready to publish."""
        assert FakeGraph().client().wait_until_finished("carousel-1") == "FINISHED"

    def test_a_failed_publish_that_went_live_is_found(self) -> None:
        """The carousel is among the account's media at the first look."""
        graph = FakeGraph(caption="Hi", published_at=timezone.now())
        client = graph.client()
        found = client.find_after_failed_publish(IG_USER_ID, "Hi", self.SINCE)
        assert found == "media-1"
        assert graph.steps() == ["recent_media"]

    @pytest.mark.parametrize("fail", [set(), {"recent_media"}])
    def test_a_failed_publish_that_is_not_live_is_none(self, fail: set[str]) -> None:
        """Never there, or never readable: None, within the bound."""
        graph = FakeGraph(caption="Hi", fail=fail)
        client = graph.client()
        assert client.find_after_failed_publish(IG_USER_ID, "Hi", self.SINCE) is None
        assert graph.steps() == ["recent_media"] * meta.PUBLISH_CHECK_ATTEMPTS

    def test_finds_the_carousel_by_caption_and_time(self) -> None:
        """The newest carousel with the caption, posted since the row."""
        graph = FakeGraph(caption="Hi", published_at=timezone.now())
        client = graph.client()
        assert client.find_published_carousel(IG_USER_ID, "Hi\n", self.SINCE) == (
            "media-1"
        )
        assert graph.calls[0].path == f"{IG_USER_ID}/media"
        assert graph.calls[0].params == {
            "fields": "id,caption,media_type,timestamp",
            "limit": "10",
        }

    @pytest.mark.parametrize(
        "item",
        [
            {"id": "m", "caption": "Hi", "media_type": "IMAGE"},
            {"id": "m", "caption": "Other", "media_type": "CAROUSEL_ALBUM"},
            {
                "id": "m",
                "caption": "Hi",
                "media_type": "CAROUSEL_ALBUM",
                "timestamp": "2020-01-01T07:00:00+0000",
            },
            {
                "id": "m",
                "caption": "Hi",
                "media_type": "CAROUSEL_ALBUM",
                "timestamp": "not a time",
            },
            {
                "id": "m",
                "caption": "Hi",
                "media_type": "CAROUSEL_ALBUM",
                "timestamp": "2026-12-06T07:00:00",
            },
            {"caption": "Hi", "media_type": "CAROUSEL_ALBUM"},
        ],
    )
    def test_nothing_matching_is_an_error(self, item: dict[str, Any]) -> None:
        """Wrong type, caption, time, a bad or naive timestamp, no id."""
        client = _client(FakeResponse({"data": [item]}))
        with pytest.raises(MetaError, match="could not be found"):
            client.find_published_carousel(IG_USER_ID, "Hi", self.SINCE)


class TestCalls:
    """Each call's path and parameters."""

    def test_image_container(self) -> None:
        """A carousel item: image_url and is_carousel_item."""
        graph = FakeGraph()
        assert graph.client().create_image_container(IG_USER_ID, "https://i/1.jpg")
        call = graph.calls[0]
        assert call.path == f"{IG_USER_ID}/media"
        assert call.params == {
            "image_url": "https://i/1.jpg",
            "is_carousel_item": "true",
        }

    def test_carousel_container(self) -> None:
        """CAROUSEL with the children comma-joined and the caption."""
        graph = FakeGraph()
        graph.client().create_carousel_container(IG_USER_ID, ["a", "b"], "Hello")
        assert graph.calls[0].params == {
            "media_type": "CAROUSEL",
            "children": "a,b",
            "caption": "Hello",
        }

    def test_publish_and_permalink(self) -> None:
        """media_publish takes creation_id; the permalink is read back."""
        graph = FakeGraph()
        client = graph.client()
        assert client.publish_media(IG_USER_ID, "carousel-1") == "media-1"
        assert graph.calls[0].params == {"creation_id": "carousel-1"}
        assert client.media_permalink("media-1") == IG_PERMALINK

    def test_feed_post_attaches_each_photo(self) -> None:
        """attached_media[i] carries {"media_fbid": id} for each photo."""
        graph = FakeGraph()
        graph.client().create_feed_post(PAGE_ID, "Caption", ["p1", "p2"])
        params = graph.calls[0].params
        assert params["message"] == "Caption"
        assert json.loads(params["attached_media[0]"]) == {"media_fbid": "p1"}
        assert json.loads(params["attached_media[1]"]) == {"media_fbid": "p2"}

    def test_unpublished_photo(self) -> None:
        """A Page photo is uploaded with published=false."""
        graph = FakeGraph()
        graph.client().upload_unpublished_photo(PAGE_ID, "https://i/1.jpg")
        assert graph.calls[0].params == {"url": "https://i/1.jpg", "published": "false"}

    def test_debug_token_asks_about_its_own_token(self) -> None:
        """input_token is the client's token; data comes back."""
        graph = FakeGraph(debug_data={"is_valid": True, "expires_at": 0})
        assert graph.client().debug_token() == {"is_valid": True, "expires_at": 0}
        assert graph.calls[0].params == {"input_token": TOKEN}


class TestStatusPoll:
    """The carousel container is polled until FINISHED, within a bound."""

    def test_waits_through_in_progress(self) -> None:
        """IN_PROGRESS twice, then FINISHED."""
        graph = FakeGraph(status_codes=["IN_PROGRESS", "IN_PROGRESS", "FINISHED"])
        graph.client().wait_until_finished("carousel-1")
        assert graph.steps() == ["status", "status", "status"]

    def test_error_status_fails(self) -> None:
        """ERROR is a failure at once."""
        graph = FakeGraph(status_codes=["ERROR"])
        with pytest.raises(MetaError, match="ERROR"):
            graph.client().wait_until_finished("carousel-1")

    def test_gives_up_after_the_bound(self) -> None:
        """Never finished: MetaError after POLL_ATTEMPTS polls."""
        graph = FakeGraph(status_codes=["IN_PROGRESS"])
        with pytest.raises(MetaError, match="not ready"):
            graph.client().wait_until_finished("carousel-1")
        assert len(graph.calls) == meta.POLL_ATTEMPTS


class TestFailures:
    """Every failure is a MetaError with a readable message."""

    def test_graph_error_message(self) -> None:
        """Meta's error message is kept."""
        response = FakeResponse({"error": {"message": "Invalid token"}}, 400)
        with pytest.raises(MetaError, match="Invalid token"):
            _client(response).media_permalink("m")

    def test_graph_error_keeps_its_numbers(self) -> None:
        """Code, subcode and trace id tell apart errors with one message."""
        graph = FakeGraph(misreport={"publish"})
        with pytest.raises(MetaError) as info:
            graph.client().publish_media(IG_USER_ID, "carousel-1")
        assert str(info.value).endswith(
            "Application request limit reached (code 4, subcode 2207051, trace Abc123)"
        )

    def test_non_2xx_without_error(self) -> None:
        """A 500 with a JSON body still fails."""
        with pytest.raises(MetaError, match="HTTP 500"):
            _client(FakeResponse({}, 500)).media_permalink("m")

    def test_not_json(self) -> None:
        """An HTML error page fails."""
        response = FakeResponse(ValueError("no json"), 502)
        with pytest.raises(MetaError, match="not JSON"):
            _client(response).media_permalink("m")

    def test_network_error(self) -> None:
        """A connection error fails, naming the exception, never the token."""
        with pytest.raises(MetaError, match="ConnectionError") as info:
            _client(requests.ConnectionError(f"boom {TOKEN}")).media_permalink("m")
        assert TOKEN not in str(info.value)

    def test_answer_without_an_id(self) -> None:
        """A create with no id fails."""
        with pytest.raises(MetaError, match="without an id"):
            _client(FakeResponse({})).publish_media(IG_USER_ID, "c")

    def test_debug_token_without_data(self) -> None:
        """debug_token with no data fails."""
        with pytest.raises(MetaError, match="without data"):
            _client(FakeResponse({})).debug_token()


class TestSettings:
    """The settings checks."""

    def test_missing_names_each_empty_one(self, settings: Settings) -> None:
        """Empty ids and token are named, in order."""
        settings.META_PAGE_ID = ""
        settings.META_IG_USER_ID = "1"
        settings.META_PAGE_TOKEN = " "
        assert missing_settings() == ["META_PAGE_ID", "META_PAGE_TOKEN"]

    def test_require_raises_with_a_clear_message(self, settings: Settings) -> None:
        """The message names the settings to set."""
        settings.META_PAGE_TOKEN = ""
        with pytest.raises(MetaNotConfigured, match="META_PAGE_TOKEN"):
            require_settings(("META_PAGE_TOKEN",))

    def test_from_settings_builds_a_client(self, settings: Settings) -> None:
        """All set: a client on the configured version."""
        settings.META_PAGE_ID = "1"
        settings.META_IG_USER_ID = "2"
        settings.META_PAGE_TOKEN = "t"
        settings.META_GRAPH_VERSION = "v26.0"
        client = MetaClient.from_settings()
        assert isinstance(client, MetaClient)
