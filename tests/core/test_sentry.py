"""
tests/core/test_sentry.py — Sentry wiring (SNOW-1181).

Covers ``apps/core/sentry.py``: ``init_sentry`` is a no-op without a DSN
and passes the privacy options when it has one; ``_before_send`` strips the
token-bearing parts of a request; ``capture_js_error`` builds one event per
browser error with the right grouping for opted-in and opted-out reports.
And the receiver hands ``js.error`` envelopes to it whatever the analytics
configuration. ``capture_download_failure`` groups a failed map download
on its stage, reason and kind (SNOW-1582), and the receiver forwards
``pwa.download.failed`` to it. Nothing reaches Sentry: ``sentry_sdk`` calls are patched.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
import sentry_sdk
from django.http import HttpRequest, HttpResponse
from django.test import Client
from django.urls import include, path
from sentry_sdk.envelope import Envelope
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.transport import Transport

from apps.core import sentry
from tests.factories import UserFactory

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sentry_sdk.types import Event


logger = logging.getLogger(__name__)


class _CapturingTransport(Transport):
    """A transport that keeps each outgoing event instead of sending it."""

    events: list[dict[str, object]] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        """Keep the envelope's events."""
        for item in envelope.items:
            if item.type == "event" and item.payload.json is not None:
                self.events.append(item.payload.json)


def _failing_view(request: HttpRequest, token: str) -> HttpResponse:
    """Log a token at INFO, then raise with a secret in scope, as a view might."""
    # Secrets are built at run time, so the source lines Sentry sends with
    # each frame do not hold them.
    logger.info("share token %s", "-".join(["info", "secret"]))
    secret_local = "-".join(["frame", "local", "secret"])
    raise RuntimeError(f"boom {len(secret_local)}")


# The project's routes too: middleware (CSP's report URI) reverses them.
urlpatterns = [
    path("boom/<str:token>/", _failing_view),
    path("", include("config.urls")),
]


@pytest.fixture
def sent_events() -> Iterator[list[dict[str, object]]]:
    """Initialise the real SDK with ``init_sentry``'s options, capturing events."""
    with patch("sentry_sdk.init") as init:
        sentry.init_sentry("https://k@o1.ingest.de.sentry.io/2", "test", "abc")
    events: list[dict[str, object]] = []
    _CapturingTransport.events = events
    sentry_sdk.init(**init.call_args.kwargs, transport=_CapturingTransport)
    try:
        with sentry_sdk.isolation_scope(), sentry_sdk.new_scope():
            yield events
    finally:
        # As tests/conftest.py leaves it: no DSN and no integrations.
        sentry_sdk.init(
            dsn="", default_integrations=False, auto_enabling_integrations=False
        )


class TestInitSentry:
    """``init_sentry`` initialises only with a DSN, and privately."""

    @pytest.mark.parametrize("dsn", ["", "   "])
    def test_empty_dsn_leaves_the_sdk_off(self, dsn: str) -> None:
        """No DSN, no init."""
        with patch("sentry_sdk.init") as init:
            assert sentry.init_sentry(dsn, "production", "abc") is False
        init.assert_not_called()

    def test_dsn_initialises_with_the_privacy_options(self) -> None:
        """User, cookies, query, bodies and locals are off; so are traces."""
        with patch("sentry_sdk.init") as init:
            assert sentry.init_sentry(
                " https://k@o1.ingest.de.sentry.io/2 ", "staging", "abc"
            )
        kwargs = init.call_args.kwargs
        assert kwargs["dsn"] == "https://k@o1.ingest.de.sentry.io/2"
        assert kwargs["environment"] == "staging"
        assert kwargs["release"] == "abc"
        assert kwargs["data_collection"] == {
            "user_info": False,
            "cookies": {"mode": "off"},
            "url_query_params": {"mode": "off"},
            "http_bodies": [],
            "stack_frame_variables": False,
            "database_query_data": False,
        }
        assert kwargs["traces_sample_rate"] == 0.0
        assert kwargs["before_send"] is sentry._before_send
        logging_integration = next(
            i for i in kwargs["integrations"] if isinstance(i, LoggingIntegration)
        )
        assert logging_integration._breadcrumb_handler is None
        assert logging_integration._logs_handler is None
        assert logging_integration._event_handler is not None


@pytest.mark.django_db
@pytest.mark.urls("tests.core.test_sentry")
def test_a_view_error_reaches_sentry_without_private_data(
    sent_events: list[dict[str, object]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Against the real SDK, a crash sends no user, cookie, body, token or local.

    SDK 3 collects all of these by default, so this guards the options
    rather than their spelling.
    """
    caplog.set_level(logging.INFO, logger=__name__)
    client = Client(raise_request_exception=False)
    client.force_login(UserFactory.create(email="skier@example.com"))
    client.cookies["share_note"] = "cookie-secret"
    client.post("/boom/url-secret/?trip_share=query-secret", {"note": "body-secret"})
    sentry_sdk.flush()

    assert sent_events
    sent = json.dumps(sent_events)
    for secret in (
        "skier@example.com",
        "cookie-secret",
        "body-secret",
        "url-secret",
        "query-secret",
        "info-secret",
        "frame-local-secret",
    ):
        assert secret not in sent, (secret, sent)
    event = sent_events[-1]
    assert "user" not in event
    assert event["transaction"] == "/boom/{token}/"


class TestBeforeSend:
    """``_before_send`` drops every place a URL token could ride."""

    def test_strips_url_query_string_and_referer(self) -> None:
        """URL, query string and Referer go; other headers stay."""
        event: Event = {
            "request": {
                "url": "https://snowdesk.info/account/verify/secret/",
                "query_string": "route_share=secret",
                "headers": {
                    "Referer": "https://snowdesk.info/?trip_share=x",
                    "Accept": "*/*",
                },
                "method": "GET",
            }
        }
        cleaned = sentry._before_send(event, {})
        assert cleaned["request"] == {"headers": {"Accept": "*/*"}, "method": "GET"}

    def test_event_without_a_request_passes_through(self) -> None:
        """A management-command error has no request to clean."""
        event: Event = {"message": "boom"}
        assert sentry._before_send(event, {}) == {"message": "boom"}


class TestCaptureJsError:
    """``capture_js_error`` groups opted-in and opted-out reports sensibly."""

    def test_opted_in_report_groups_on_message_and_file(self) -> None:
        """The full report keeps its diagnostics as extras."""
        props = {
            "kind": "error",
            "pathname": "/map/",
            "message": "TypeError: x is undefined",
            "filename": "/static/js/map.js",
            "lineno": 10,
            "colno": 4,
            "stack": "at f (/static/js/map.js:10:4)",
        }
        with patch("sentry_sdk.capture_event") as capture:
            sentry.capture_js_error(props, client_version="v1", platform="ios")
        event = capture.call_args.args[0]
        assert event["level"] == "error"
        assert event["message"] == "TypeError: x is undefined"
        assert event["fingerprint"] == [
            "js.error",
            "TypeError: x is undefined",
            "/static/js/map.js",
        ]
        assert event["tags"]["pathname"] == "/map/"
        assert event["tags"]["client_version"] == "v1"
        assert event["tags"]["platform"] == "ios"
        assert event["extra"] == {
            "filename": "/static/js/map.js",
            "lineno": 10,
            "colno": 4,
            "stack": "at f (/static/js/map.js:10:4)",
        }

    def test_opted_out_report_groups_on_page_and_kind(self) -> None:
        """Only ``kind`` and ``pathname``: still one issue per broken page."""
        with patch("sentry_sdk.capture_event") as capture:
            sentry.capture_js_error(
                {"kind": "unhandledrejection", "pathname": "/map/"},
                client_version="v1",
                platform=None,
            )
        event = capture.call_args.args[0]
        assert event["fingerprint"] == ["js.error", "/map/", "unhandledrejection"]
        assert event["message"] == "JavaScript unhandledrejection on /map/"
        assert event["tags"]["platform"] == ""
        assert event["extra"] == {}


class TestForeignJsErrors:
    """Errors thrown by link scanners' own scripts never reach Sentry."""

    @pytest.mark.parametrize(
        "message",
        [
            "Object Not Found Matching Id:2, MethodName:update, ParamCount:4",
            "Object Not Found Matching Id:13, MethodName:simulateEvent, ParamCount:1",
        ],
    )
    def test_link_scanner_rejection_is_dropped(self, message: str) -> None:
        """The Outlook Safe Links rejection on the access page is not sent."""
        with patch("sentry_sdk.capture_event") as capture:
            sentry.capture_js_error(
                {
                    "kind": "unhandledrejection",
                    "pathname": "/account/access/abc123/",
                    "message": message,
                },
                client_version="v1",
                platform="web",
            )
        capture.assert_not_called()

    def test_similar_message_of_our_own_is_still_sent(self) -> None:
        """Only the exact scanner shape is dropped, not anything mentioning it."""
        with patch("sentry_sdk.capture_event") as capture:
            sentry.capture_js_error(
                {
                    "kind": "error",
                    "pathname": "/map/",
                    "message": "Error: Object Not Found Matching Id:2 in route store",
                },
                client_version="v1",
                platform="web",
            )
        capture.assert_called_once()


class TestTokenPathsNeverLeave:
    """A token in the page path is replaced by the route pattern (Codex P1)."""

    def test_opted_out_report_on_a_token_route(self) -> None:
        """The pathname tag, message and fingerprint carry the pattern."""
        with patch("sentry_sdk.capture_event") as capture:
            sentry.capture_js_error(
                {"kind": "error", "pathname": "/account/access/s3cret/"},
                client_version="v1",
                platform=None,
            )
        event = capture.call_args.args[0]
        assert "s3cret" not in repr(event)
        assert event["tags"]["pathname"] == "/account/access/<str:token>/"

    def test_inline_script_frames_on_a_token_route(self) -> None:
        """An inline script's filename and stack are the document URL."""
        props = {
            "kind": "error",
            "pathname": "/account/access/s3cret/",
            "message": "ReferenceError: y",
            "filename": "https://snowdesk.info/account/access/s3cret/",
            "lineno": 1,
            "stack": "at https://snowdesk.info/account/access/s3cret/:1:1",
        }
        with patch("sentry_sdk.capture_event") as capture:
            sentry.capture_js_error(props, client_version="v1", platform="web")
        event = capture.call_args.args[0]
        assert "s3cret" not in repr(event)
        assert event["extra"]["filename"] == (
            "https://snowdesk.info/account/access/<str:token>/"
        )

    def test_unresolvable_path_is_replaced(self) -> None:
        """A path the URLconf does not know could carry anything."""
        with patch("sentry_sdk.capture_event") as capture:
            sentry.capture_js_error(
                {"kind": "error", "pathname": "/nope/abc/"},
                client_version="v1",
                platform=None,
            )
        assert capture.call_args.args[0]["tags"]["pathname"] == "?"


def _js_error_envelope(**properties: object) -> dict[str, object]:
    """Return a minimal ``js.error`` envelope."""
    return {
        "event": "js.error",
        "timestamp": "2026-10-22T10:00:00+00:00",
        "client_version": "v1",
        "platform": "web",
        "properties": properties,
    }


@pytest.mark.django_db
class TestReceiverForwardsJsErrors:
    """``/api/telemetry`` hands ``js.error`` to Sentry, and nothing else."""

    def test_js_error_is_forwarded(self) -> None:
        """A ``js.error`` envelope reaches Sentry's capture helper."""
        with patch("apps.core.sentry.capture_js_error") as capture:
            response = Client().post(
                "/api/telemetry",
                data=json.dumps(_js_error_envelope(kind="error", pathname="/map/")),
                content_type="application/json",
            )
        assert response.status_code == 204
        capture.assert_called_once_with(
            {"kind": "error", "pathname": "/map/"},
            client_version="v1",
            platform="web",
        )

    def test_other_events_are_not_forwarded(self) -> None:
        """A PWA lifecycle event is not an error."""
        envelope = _js_error_envelope()
        envelope["event"] = "pwa.sw.installed"
        with patch("apps.core.sentry.capture_js_error") as capture:
            Client().post(
                "/api/telemetry",
                data=json.dumps(envelope),
                content_type="application/json",
            )
        capture.assert_not_called()


class TestCaptureDownloadFailure:
    """``capture_download_failure`` makes one issue per stage, reason, kind."""

    def test_groups_on_stage_reason_and_kind(self) -> None:
        """The fingerprint, tags and extras of a failed download."""
        props = {
            "run_kind": "region",
            "outcome": "failed",
            "stage": "warm",
            "reason": "failed",
            "kind": "not-found",
            "planned": 10,
            "ok": 8,
            "failed": 2,
            "failures": [
                {"path": "/t/1.pbf", "status": 404, "kind": "not-found"},
                {"path": "/t/2.pbf?k=1", "status": None, "kind": "connection"},
            ],
        }
        with patch("sentry_sdk.capture_event") as capture:
            sentry.capture_download_failure(props, client_version="v1", platform="ios")
        event = capture.call_args.args[0]
        assert event["fingerprint"] == [
            "pwa.download.failed",
            "warm",
            "failed",
            "not-found",
        ]
        assert event["tags"]["run_kind"] == "region"
        assert event["tags"]["stage"] == "warm"
        assert event["tags"]["failure_kind"] == "not-found"
        assert event["tags"]["client_version"] == "v1"
        assert event["tags"]["platform"] == "ios"
        assert event["extra"] == {
            "planned": 10,
            "ok": 8,
            "failed": 2,
            "failures": [
                {"path": "/t/1.pbf", "status": 404, "kind": "not-found"},
                {"path": "/t/2.pbf", "status": None, "kind": "connection"},
            ],
        }
        assert "?" not in json.dumps(event)

    def test_clamps_what_skipped_the_schema(self) -> None:
        """Long values are cut, paths lose ``?`` and ``#``, five at most."""
        failure = {"path": "/t/1.pbf#x" + "y" * 400, "status": 404, "kind": "k" * 99}
        with patch("sentry_sdk.capture_event") as capture:
            sentry.capture_download_failure(
                {
                    "stage": "s" * 99,
                    "reason": "r" * 99,
                    "kind": "k" * 99,
                    "failures": [failure] * 9,
                },
                client_version="v1",
                platform=None,
            )
        event = capture.call_args.args[0]
        assert event["fingerprint"] == [
            "pwa.download.failed",
            "s" * 40,
            "r" * 40,
            "k" * 40,
        ]
        assert len(event["extra"]["failures"]) == 5
        assert event["extra"]["failures"][0] == {
            "path": "/t/1.pbf",
            "status": 404,
            "kind": "k" * 40,
        }

    def test_a_stopped_run_with_no_failures(self) -> None:
        """A run the device stopped mid-way still groups, with an empty list."""
        with patch("sentry_sdk.capture_event") as capture:
            sentry.capture_download_failure(
                {
                    "run_kind": "sync",
                    "outcome": "stopped",
                    "stage": "warm",
                    "reason": "stopped",
                    "kind": "stopped",
                    "planned": 12,
                    "ok": 4,
                },
                client_version="v1",
                platform=None,
            )
        event = capture.call_args.args[0]
        assert event["fingerprint"] == [
            "pwa.download.failed",
            "warm",
            "stopped",
            "stopped",
        ]
        assert event["extra"] == {"planned": 12, "ok": 4, "failures": []}
        assert event["tags"]["platform"] == ""


_LOST = {"status": None, "kind": "connection"}


class TestDeviceSideFailures:
    """A run that says only the device went quiet makes no Sentry issue."""

    @pytest.mark.parametrize(
        "properties",
        [
            # 2D/2C: a background Sync on a phone that lost its network.
            {
                "run_kind": "sync",
                "outcome": "failed",
                "stage": "content-plan",
                "reason": "failed",
                "kind": "connection",
                "planned": 49,
                "ok": 5,
                "failed": 43,
                "answered": 0,
                "failures": [{"path": "/api/area-items/", **_LOST}] * 5,
            },
            # A client from before ``answered``, whose list is every failure.
            {
                "run_kind": "sync",
                "outcome": "failed",
                "stage": "warm",
                "reason": "network",
                "kind": "connection",
                "failed": 2,
                "failures": [{"path": "/a/", **_LOST}] * 2,
            },
            # 2B: closed before it planned anything.
            {
                "run_kind": "sync",
                "outcome": "stopped",
                "reason": "stopped",
                "kind": "stopped",
                "planned": 0,
                "ok": 0,
                "failed": 0,
                "failures": [],
            },
        ],
        ids=[
            "sync-lost-connection",
            "old-client-whole-list",
            "stopped-before-planning",
        ],
    )
    def test_is_not_sent(self, properties: dict[str, object]) -> None:
        """Neither shape reaches capture_event."""
        with patch("sentry_sdk.capture_event") as capture:
            sentry.capture_download_failure(
                properties, client_version="v1", platform="android"
            )
        capture.assert_not_called()

    @pytest.mark.parametrize(
        "change",
        [
            {"run_kind": "region"},
            {
                "failures": [
                    {"path": "/a/", **_LOST},
                    {"path": "/b/", "status": 503, "kind": "connection"},
                ]
            },
            {"failures": [{"path": "/a/", "status": None, "kind": "not-found"}]},
            {"kind": "server"},
            # Codex on #1855: five lost connections, then a 503 not in the list.
            {"answered": 1, "failed": 6},
            # A client from before ``answered`` with failures beyond the five.
            {"answered": None, "failed": 6},
        ],
        ids=[
            "reader-started",
            "one-answered",
            "one-not-found",
            "not-connection",
            "answered-beyond-the-five",
            "old-client-partial-list",
        ],
    )
    def test_anything_else_is_sent(self, change: dict[str, object]) -> None:
        """A reader's own run, or any failure the server answered, is sent."""
        properties: dict[str, object] = {
            "run_kind": "sync",
            "outcome": "failed",
            "stage": "warm",
            "reason": "network",
            "kind": "connection",
            "failed": 1,
            "answered": 0,
            "failures": [{"path": "/a/", **_LOST}],
            **change,
        }
        if properties["answered"] is None:
            del properties["answered"]
        with patch("sentry_sdk.capture_event") as capture:
            sentry.capture_download_failure(
                properties, client_version="v1", platform="android"
            )
        capture.assert_called_once()


def _download_failed_envelope(**properties: object) -> dict[str, object]:
    """Return a minimal ``pwa.download.failed`` envelope."""
    base: dict[str, object] = {
        "run_kind": "custom",
        "outcome": "failed",
        "stage": "content-plan",
        "reason": "failed",
        "kind": "not-found",
        "planned": 3,
        "ok": 2,
        "failed": 1,
        "failures": [{"path": "/api/ski-tours/", "status": 404, "kind": "not-found"}],
    }
    base.update(properties)
    return {
        "event": "pwa.download.failed",
        "timestamp": "2026-11-29T10:00:00+00:00",
        "client_version": "v1",
        "platform": "web",
        "properties": base,
    }


@pytest.mark.django_db
class TestReceiverForwardsDownloadFailures:
    """``/api/telemetry`` hands ``pwa.download.failed`` to Sentry."""

    def test_a_failed_download_is_forwarded(self) -> None:
        """The envelope is accepted and reaches the capture helper."""
        envelope = _download_failed_envelope()
        with patch("apps.core.sentry.capture_download_failure") as capture:
            response = Client().post(
                "/api/telemetry",
                data=json.dumps(envelope),
                content_type="application/json",
            )
        assert response.status_code == 204
        capture.assert_called_once_with(
            envelope["properties"], client_version="v1", platform="web"
        )

    def test_a_malformed_event_is_refused(self) -> None:
        """A path with a query string is a 400, and nothing is forwarded."""
        envelope = _download_failed_envelope(
            failures=[{"path": "/t/1.pbf?key=x", "status": 404, "kind": "not-found"}]
        )
        with patch("apps.core.sentry.capture_download_failure") as capture:
            response = Client().post(
                "/api/telemetry",
                data=json.dumps(envelope),
                content_type="application/json",
            )
        assert response.status_code == 400
        capture.assert_not_called()

    @pytest.mark.parametrize(
        "properties",
        [
            {"run_kind": ["region"]},
            {"outcome": {"a": 1}},
            {"stage": ["warm"]},
            {"kind": {"kind": "not-found"}},
            {"reason": ["failed"]},
            {"failures": [{"path": "/t/1.pbf", "status": 404, "kind": ["server"]}]},
            {"failures": [{"path": "/t/1.pbf", "status": 404, "kind": {"k": 1}}]},
        ],
    )
    def test_a_list_or_dict_value_is_a_400(self, properties: dict[str, object]) -> None:
        """An unhashable value is refused as malformed, never a 500."""
        with patch("apps.core.sentry.capture_download_failure") as capture:
            response = Client().post(
                "/api/telemetry",
                data=json.dumps(_download_failed_envelope(**properties)),
                content_type="application/json",
            )
        assert response.status_code == 400
        capture.assert_not_called()

    def test_a_js_error_is_not_a_download_failure(self) -> None:
        """Other events never reach the download helper."""
        with patch("apps.core.sentry.capture_download_failure") as capture:
            Client().post(
                "/api/telemetry",
                data=json.dumps(_js_error_envelope(kind="error", pathname="/map/")),
                content_type="application/json",
            )
        capture.assert_not_called()


def test_sentry_is_off_in_the_test_suite() -> None:
    """The settings-time init did not start a sending client for tests."""
    import sentry_sdk

    client = sentry_sdk.get_client()
    assert not client.dsn
    assert getattr(client, "transport", None) is None
