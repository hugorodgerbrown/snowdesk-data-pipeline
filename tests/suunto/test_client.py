"""
tests/suunto/test_client.py — SuuntoClient's requests and error mapping (SNOW-1535).

Every call goes through a mocked ``requests.Session``: what is asserted is
the request Snowdesk would send (URL, headers, body, timeout) and how each
kind of answer maps onto ``SuuntoAuthExpired`` / ``SuuntoError``. The
refresh-once-on-401 rule is the service's and is covered in
``tests/suunto/test_services.py``.

SNOW-1652: ``list_workouts`` sends its window in epoch milliseconds with
``limit``, ``offset`` and ``filter-by-modification-time=false`` and reads
the ``payload`` of Suunto's envelope; a non-null ``error`` raises.
``export_fit`` gets the FIT bytes for a quoted key.
"""

from __future__ import annotations

import base64
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from django.utils import timezone
from pytest_django.fixtures import Settings

from apps.suunto.client import (
    REQUEST_TIMEOUT,
    SuuntoAuthExpired,
    SuuntoClient,
    SuuntoError,
    _jwt_claims,
)


def _response(status: int = 200, body: Any = None, text: str | None = None) -> Any:
    """Build a real ``requests.Response`` with a status and a body."""
    response = requests.Response()
    response.status_code = status
    if text is not None:
        response._content = text.encode()
    elif body is not None:
        response._content = json.dumps(body).encode()
    else:
        response._content = b""
    response.url = "https://suunto.test/"
    return response


def _jwt(claims: dict[str, Any]) -> str:
    """Return an unsigned JWT carrying ``claims``."""

    def part(value: dict[str, Any]) -> str:
        raw = json.dumps(value).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    return f"{part({'alg': 'none'})}.{part(claims)}.sig"


def _client(*responses: Any) -> tuple[SuuntoClient, MagicMock]:
    """Return a client whose session answers ``responses`` in turn."""
    session = MagicMock(spec=requests.Session)
    session.request.side_effect = list(responses)
    session.get.side_effect = list(responses)
    return SuuntoClient(session=session), session


class TestAuthorizeUrl:
    """The consent URL is on the OAuth host and carries the four fields."""

    def test_names_the_client_redirect_and_state(self) -> None:
        client, _ = _client()
        url = client.authorize_url("https://snowdesk.test/cb/", "nonce-1")
        parts = urlsplit(url)
        assert f"{parts.scheme}://{parts.netloc}{parts.path}" == (
            "http://127.0.0.1:9/suunto-oauth/oauth/authorize"
        )
        assert parse_qs(parts.query) == {
            "response_type": ["code"],
            "client_id": ["test-client"],
            "redirect_uri": ["https://snowdesk.test/cb/"],
            "state": ["nonce-1"],
        }


class TestTokenExchange:
    """The code and refresh grants: Basic auth, a form body, the answer."""

    def test_exchange_posts_the_code_with_basic_auth(self) -> None:
        client, session = _client(
            _response(
                body={
                    "access_token": "acc",
                    "refresh_token": "ref",
                    "expires_in": 3600,
                    "user": "hugo.rb",
                }
            )
        )
        tokens = client.exchange_code("the-code", "https://snowdesk.test/cb/")

        method, url = session.request.call_args.args
        kwargs = session.request.call_args.kwargs
        assert method == "POST"
        assert url == "http://127.0.0.1:9/suunto-oauth/oauth/token"
        assert kwargs["auth"] == ("test-client", "test-secret")
        assert kwargs["data"] == {
            "grant_type": "authorization_code",
            "code": "the-code",
            "redirect_uri": "https://snowdesk.test/cb/",
        }
        assert kwargs["timeout"] == REQUEST_TIMEOUT
        assert tokens.access_token == "acc"
        assert tokens.refresh_token == "ref"
        assert tokens.username == "hugo.rb"
        expected = timezone.now() + timedelta(seconds=3600)
        assert abs((tokens.expires_at - expected).total_seconds()) < 5
        assert tokens.expires_at.tzinfo is not None

    def test_expiry_and_username_fall_back_to_the_jwt(self) -> None:
        exp = int(datetime(2030, 1, 1, tzinfo=UTC).timestamp())
        access = _jwt({"exp": exp, "user": "from.jwt"})
        client, _ = _client(
            _response(body={"access_token": access, "refresh_token": "r"})
        )
        tokens = client.exchange_code("c", "https://snowdesk.test/cb/")
        assert tokens.expires_at == datetime(2030, 1, 1, tzinfo=UTC)
        assert tokens.username == "from.jwt"

    def test_no_expiry_anywhere_gives_a_short_one(self) -> None:
        client, _ = _client(
            _response(body={"access_token": "opaque", "refresh_token": "r"})
        )
        tokens = client.exchange_code("c", "https://snowdesk.test/cb/")
        assert tokens.expires_at < timezone.now() + timedelta(minutes=10)
        assert tokens.username == ""

    def test_refresh_posts_the_refresh_grant(self) -> None:
        client, session = _client(
            _response(body={"access_token": "acc2", "expires_in": 60})
        )
        tokens = client.refresh("old-refresh")

        assert session.request.call_args.kwargs["data"] == {
            "grant_type": "refresh_token",
            "refresh_token": "old-refresh",
        }
        assert tokens.access_token == "acc2"
        # No new refresh token issued: the old one is kept.
        assert tokens.refresh_token == "old-refresh"

    def test_an_answer_without_an_access_token_is_an_error(self) -> None:
        client, _ = _client(_response(body={"error": "nope"}))
        with pytest.raises(SuuntoError):
            client.exchange_code("c", "https://snowdesk.test/cb/")

    def test_a_non_json_answer_is_an_error(self) -> None:
        client, _ = _client(_response(text="<html>"))
        with pytest.raises(SuuntoError):
            client.refresh("r")

    def test_a_non_object_answer_is_an_error(self) -> None:
        client, _ = _client(_response(body=["a"]))
        with pytest.raises(SuuntoError):
            client.refresh("r")

    @pytest.mark.parametrize("status", [400, 401])
    def test_a_refused_refresh_is_auth_expired(self, status: int) -> None:
        """401, or OAuth's 400 ``invalid_grant``: only reconnecting helps."""
        client, _ = _client(_response(status, body={"error": "invalid_grant"}))
        with pytest.raises(SuuntoAuthExpired) as caught:
            client.refresh("r")
        assert caught.value.status_code == status

    def test_a_refresh_that_fails_otherwise_is_not_auth_expired(self) -> None:
        """A Suunto outage must not cost the reader their connection."""
        client, _ = _client(_response(503, text="down"))
        with pytest.raises(SuuntoError) as caught:
            client.refresh("r")
        assert not isinstance(caught.value, SuuntoAuthExpired)
        assert caught.value.status_code == 503


class TestImportRoute:
    """The upload: the GPX body, its content type and the three headers."""

    def test_posts_the_gpx_with_bearer_and_subscription_key(self) -> None:
        client, session = _client(_response(body={"id": "route-1"}))
        answer = client.import_route("acc", "<gpx>Schwarzhorn</gpx>")

        method, url = session.request.call_args.args
        kwargs = session.request.call_args.kwargs
        assert method == "POST"
        assert url == "http://127.0.0.1:9/suunto-api/v2/route/import"
        assert kwargs["data"] == b"<gpx>Schwarzhorn</gpx>"
        assert kwargs["headers"] == {
            "Content-Type": "application/gpx+xml",
            "Authorization": "Bearer acc",
            "Ocp-Apim-Subscription-Key": "test-subscription-key",
        }
        assert kwargs["params"] is None
        assert kwargs["timeout"] == REQUEST_TIMEOUT
        assert answer == {"id": "route-1"}

    def test_activity_ids_go_in_the_query(self, settings: Settings) -> None:
        settings.SUUNTO_ROUTE_ACTIVITY_IDS = ["22", "31"]
        client, session = _client(_response(body={}))
        client.import_route("acc", "<gpx/>")
        assert session.request.call_args.kwargs["params"] == {"activities": "22,31"}

    def test_an_empty_or_odd_answer_is_still_a_success(self) -> None:
        client, _ = _client(
            _response(201), _response(text="not json"), _response(body=["x"])
        )
        assert client.import_route("acc", "<gpx/>") == {}
        assert client.import_route("acc", "<gpx/>") == {}
        assert client.import_route("acc", "<gpx/>") == {"result": ["x"]}

    def test_401_is_auth_expired(self) -> None:
        client, _ = _client(_response(401, text="expired"))
        with pytest.raises(SuuntoAuthExpired):
            client.import_route("acc", "<gpx/>")

    @pytest.mark.parametrize("status", [400, 403, 409, 500, 503])
    def test_other_refusals_are_suunto_errors(self, status: int) -> None:
        client, _ = _client(_response(status, text="no"))
        with pytest.raises(SuuntoError) as caught:
            client.import_route("acc", "<gpx/>")
        assert not isinstance(caught.value, SuuntoAuthExpired)

    def test_a_timeout_is_a_suunto_error(self) -> None:
        client, _ = _client(requests.Timeout())
        with pytest.raises(SuuntoError):
            client.import_route("acc", "<gpx/>")

    def test_a_connection_failure_is_a_suunto_error(self) -> None:
        client, _ = _client(requests.ConnectionError())
        with pytest.raises(SuuntoError):
            client.import_route("acc", "<gpx/>")

    def test_a_refusal_is_logged_truncated_and_without_the_token(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        client, _ = _client(_response(500, text="x" * 2000))
        with caplog.at_level(logging.WARNING, logger="apps.suunto.client"):
            with pytest.raises(SuuntoError):
                client.import_route("secret-access-token", "<gpx/>")
        assert "answered 500" in caplog.text
        assert "x" * 501 not in caplog.text
        assert "secret-access-token" not in caplog.text


class TestListWorkouts:
    """SNOW-1652: one page of workouts, by start time."""

    _SINCE = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
    _UNTIL = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)

    def test_sends_the_window_and_the_two_headers(self) -> None:
        workout = {"workoutKey": "wk1", "activityId": 5, "startTime": 1}
        client, session = _client(
            _response(
                body={
                    "error": None,
                    "payload": [workout],
                    "metadata": {"workoutcount": "1", "until": "1"},
                }
            )
        )

        page = client.list_workouts(
            "acc", self._SINCE, self._UNTIL, limit=50, offset=100
        )

        method, url = session.request.call_args.args
        kwargs = session.request.call_args.kwargs
        assert method == "GET"
        assert url == "http://127.0.0.1:9/suunto-api/v3/workouts"
        assert kwargs["params"] == {
            "since": str(int(self._SINCE.timestamp() * 1000)),
            "until": str(int(self._UNTIL.timestamp() * 1000)),
            "limit": "50",
            "offset": "100",
            "filter-by-modification-time": "false",
        }
        assert kwargs["headers"] == {
            "Authorization": "Bearer acc",
            "Ocp-Apim-Subscription-Key": "test-subscription-key",
        }
        assert page == [workout]

    def test_a_null_payload_is_an_empty_page(self) -> None:
        client, _ = _client(_response(body={"error": None, "payload": None}))
        assert client.list_workouts("acc", self._SINCE, self._UNTIL) == []

    @pytest.mark.parametrize(
        "body",
        [
            {"error": {"code": "E1", "description": "bad"}, "payload": []},
            {"error": None, "payload": {"not": "a list"}},
            ["not", "an", "object"],
        ],
    )
    def test_an_error_or_a_bad_envelope_raises(self, body: Any) -> None:
        client, _ = _client(_response(body=body))
        with pytest.raises(SuuntoError):
            client.list_workouts("acc", self._SINCE, self._UNTIL)

    def test_an_answer_that_is_not_json_raises(self) -> None:
        client, _ = _client(_response(text="<html>"))
        with pytest.raises(SuuntoError):
            client.list_workouts("acc", self._SINCE, self._UNTIL)

    def test_401_is_auth_expired(self) -> None:
        client, _ = _client(_response(401, text="expired"))
        with pytest.raises(SuuntoAuthExpired):
            client.list_workouts("acc", self._SINCE, self._UNTIL)


class TestExportFit:
    """SNOW-1652: one workout's FIT file."""

    def test_gets_the_fit_bytes_for_the_key(self) -> None:
        response = _response()
        response._content = b"\x0e\x20FIT-bytes"
        client, session = _client(response)

        raw = client.export_fit("acc", "wk/1")

        method, url = session.request.call_args.args
        assert method == "GET"
        assert url == "http://127.0.0.1:9/suunto-api/v3/workouts/wk%2F1/fit"
        assert session.request.call_args.kwargs["headers"] == {
            "Authorization": "Bearer acc",
            "Ocp-Apim-Subscription-Key": "test-subscription-key",
        }
        assert raw == b"\x0e\x20FIT-bytes"

    def test_an_empty_answer_raises(self) -> None:
        client, _ = _client(_response(200))
        with pytest.raises(SuuntoError):
            client.export_fit("acc", "wk1")

    def test_401_is_auth_expired(self) -> None:
        client, _ = _client(_response(401, text="expired"))
        with pytest.raises(SuuntoAuthExpired):
            client.export_fit("acc", "wk1")


class TestDeauthorize:
    """Revoking is best effort: nothing it meets raises."""

    def test_sends_the_bearer_to_the_oauth_host(self) -> None:
        client, session = _client(_response(200))
        client.deauthorize("acc")
        url = session.get.call_args.args[0]
        assert url == (
            "http://127.0.0.1:9/suunto-oauth/oauth/deauthorize?client_id=test-client"
        )
        assert session.get.call_args.kwargs["headers"] == {
            "Authorization": "Bearer acc"
        }

    def test_a_refusal_is_swallowed(self) -> None:
        client, _ = _client(_response(500, text="no"))
        client.deauthorize("acc")

    def test_a_connection_failure_is_swallowed(self) -> None:
        client, _ = _client(requests.ConnectionError())
        client.deauthorize("acc")


class TestJwtClaims:
    """The unverified read of a JWT's payload."""

    def test_reads_the_payload(self) -> None:
        assert _jwt_claims(_jwt({"user": "a"})) == {"user": "a"}

    @pytest.mark.parametrize("token", ["opaque", "a.b", "a.!!!.c", "a.WzFd.c"])
    def test_anything_else_is_empty(self, token: str) -> None:
        assert _jwt_claims(token) == {}
