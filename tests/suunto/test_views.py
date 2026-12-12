"""
tests/suunto/test_views.py — Connect, callback, disconnect and send (SNOW-1535).

Every Suunto call is mocked: ``SuuntoClient`` is patched where the views and
services import it. What is asserted is each view's gates (the flag, the
sign-in, HTMX, ownership), the OAuth ``state`` check, and what each outcome
leaves stored and renders.

SNOW-1652, suunto_webhook: a valid signature answers 200 and enqueues
exactly one import, a bad, missing or non-ASCII one answers 401 and
enqueues none; a body over 16 KiB is 413 and a rate-limited post 429;
a wrong type, an unknown username, a non-snow activity, the switch off, a
start one second before ``import_since`` and a workout already in each
enqueue none; one second after enqueues one. suunto_import_toggle: a plain
request is 400, the switch's state and the last-import line render, and
either flag off is 404.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from pytest_django.fixtures import Settings
from waffle.testutils import override_flag

from apps.suunto.client import SuuntoAuthExpired, SuuntoError, SuuntoTokens
from apps.suunto.models import SuuntoConnection
from tests.factories import AccountFactory, RouteFactory, UserFactory
from tests.suunto.factories import (
    SuuntoConnectionFactory,
    SuuntoImportedWorkoutFactory,
)

HTMX: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}
FLAG = "suunto_route_sync"
STATE_KEY = "suunto_oauth_state"


def _tokens() -> SuuntoTokens:
    """Return tokens as a code exchange would."""
    return SuuntoTokens(
        access_token="acc",
        refresh_token="ref",
        expires_at=timezone.now() + timedelta(hours=1),
        username="hugo.rb",
    )


def _send_url(uuid: object) -> str:
    """Return the send URL for a route uuid."""
    return reverse("suunto:send", args=[uuid])


def _with_state(client: Client, state: str = "the-state") -> None:
    """Hold an OAuth state nonce in the client's session."""
    session = client.session
    session[STATE_KEY] = state
    session.save()


@pytest.fixture
def flag_on() -> Any:
    """Turn the suunto_route_sync flag on for the test."""
    with override_flag(FLAG, active=True):
        yield


@pytest.fixture
def mock_client() -> Any:
    """Patch the client class the views and the service build."""
    instance = MagicMock()
    instance.authorize_url.return_value = "https://suunto.test/oauth/authorize?x=1"
    instance.exchange_code.return_value = _tokens()
    instance.import_route.return_value = {"id": "r1"}
    with (
        patch("apps.suunto.views.SuuntoClient", return_value=instance),
        patch("apps.suunto.services.SuuntoClient", return_value=instance),
    ):
        yield instance


# ---------------------------------------------------------------------------
# The flag
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestFlagOff:
    """Every view is a 404 outside the flag."""

    @override_flag(FLAG, active=False)
    def test_every_view_is_404(self, client: Client, mock_client: Any) -> None:
        connection = SuuntoConnectionFactory.create()
        route = RouteFactory.create(user=connection.user)
        client.force_login(connection.user)

        assert client.get(reverse("suunto:connect")).status_code == 404
        assert client.get(reverse("suunto:callback")).status_code == 404
        assert client.post(reverse("suunto:disconnect"), **HTMX).status_code == 404
        assert client.post(_send_url(route.uuid), **HTMX).status_code == 404
        assert SuuntoConnection.objects.exists()
        mock_client.import_route.assert_not_called()


# ---------------------------------------------------------------------------
# suunto_connect
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.usefixtures("flag_on")
class TestConnect:
    """Off to Suunto with a fresh nonce."""

    def test_redirects_to_suunto_with_a_session_state(
        self, client: Client, mock_client: Any
    ) -> None:
        client.force_login(UserFactory.create())

        response = client.get(reverse("suunto:connect"))

        assert response.status_code == 302
        assert response["Location"] == "https://suunto.test/oauth/authorize?x=1"
        redirect_uri, state = mock_client.authorize_url.call_args.args
        assert redirect_uri == "http://testserver/suunto/callback/"
        assert state and client.session[STATE_KEY] == state

    def test_each_connect_gets_a_new_state(
        self, client: Client, mock_client: Any
    ) -> None:
        client.force_login(UserFactory.create())
        client.get(reverse("suunto:connect"))
        first = client.session[STATE_KEY]
        client.get(reverse("suunto:connect"))
        assert client.session[STATE_KEY] != first

    def test_signed_out_goes_to_sign_in(self, client: Client) -> None:
        response = client.get(reverse("suunto:connect"))
        assert response.status_code == 302
        location = urlsplit(response["Location"])
        assert location.path == reverse("accounts:sign_in")
        assert parse_qs(location.query)["next"] == [reverse("accounts:settings")]

    def test_post_is_refused(self, client: Client) -> None:
        client.force_login(UserFactory.create())
        assert client.post(reverse("suunto:connect")).status_code == 405

    @pytest.mark.parametrize(
        "setting",
        [
            "SUUNTO_CLIENT_ID",
            "SUUNTO_CLIENT_SECRET",
            "SUUNTO_TOKEN_ENCRYPTION_KEY",
        ],
    )
    def test_unconfigured_goes_back_to_settings(
        self, client: Client, mock_client: Any, settings: Settings, setting: str
    ) -> None:
        setattr(settings, setting, "")
        client.force_login(UserFactory.create())

        response = client.get(reverse("suunto:connect"))

        assert response.status_code == 302
        assert response["Location"] == f"{reverse('accounts:settings')}#devices"
        mock_client.authorize_url.assert_not_called()


# ---------------------------------------------------------------------------
# suunto_callback
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.usefixtures("flag_on")
class TestCallback:
    """The state check, the exchange, and where the reader lands."""

    def test_a_good_callback_stores_the_tokens_and_goes_to_settings(
        self, client: Client, mock_client: Any
    ) -> None:
        user = UserFactory.create()
        client.force_login(user)
        _with_state(client)

        response = client.get(
            reverse("suunto:callback"), {"code": "the-code", "state": "the-state"}
        )

        assert response.status_code == 302
        assert response["Location"] == f"{reverse('accounts:settings')}#devices"
        mock_client.exchange_code.assert_called_once_with(
            "the-code", "http://testserver/suunto/callback/"
        )
        connection = SuuntoConnection.objects.get(user=user)
        assert connection.access_token == "acc"
        assert connection.refresh_token == "ref"
        assert connection.username == "hugo.rb"
        assert STATE_KEY not in client.session

    @pytest.mark.parametrize(
        "params",
        [
            {"code": "c", "state": "someone-elses"},
            {"code": "c"},
            {"code": "c", "state": ""},
        ],
    )
    def test_a_bad_or_missing_state_is_refused(
        self, client: Client, mock_client: Any, params: dict[str, str]
    ) -> None:
        client.force_login(UserFactory.create())
        _with_state(client)

        response = client.get(reverse("suunto:callback"), params)

        assert response.status_code == 400
        mock_client.exchange_code.assert_not_called()
        assert not SuuntoConnection.objects.exists()

    def test_a_state_with_no_session_nonce_is_refused(
        self, client: Client, mock_client: Any
    ) -> None:
        client.force_login(UserFactory.create())
        response = client.get(reverse("suunto:callback"), {"code": "c", "state": "s"})
        assert response.status_code == 400
        mock_client.exchange_code.assert_not_called()

    def test_a_state_is_good_once(self, client: Client, mock_client: Any) -> None:
        client.force_login(UserFactory.create())
        _with_state(client)
        params = {"code": "c", "state": "the-state"}
        assert client.get(reverse("suunto:callback"), params).status_code == 302
        assert client.get(reverse("suunto:callback"), params).status_code == 400

    def test_no_code_is_refused(self, client: Client, mock_client: Any) -> None:
        client.force_login(UserFactory.create())
        _with_state(client)
        response = client.get(reverse("suunto:callback"), {"state": "the-state"})
        assert response.status_code == 400

    def test_a_declined_consent_goes_back_unconnected(
        self, client: Client, mock_client: Any
    ) -> None:
        client.force_login(UserFactory.create())
        _with_state(client)

        response = client.get(
            reverse("suunto:callback"), {"error": "access_denied", "state": "x"}
        )

        assert response.status_code == 302
        assert response["Location"] == f"{reverse('accounts:settings')}#devices"
        mock_client.exchange_code.assert_not_called()
        assert not SuuntoConnection.objects.exists()

    def test_a_failed_exchange_goes_back_unconnected(
        self, client: Client, mock_client: Any
    ) -> None:
        client.force_login(UserFactory.create())
        _with_state(client)
        mock_client.exchange_code.side_effect = SuuntoError("down")

        response = client.get(
            reverse("suunto:callback"), {"code": "c", "state": "the-state"}
        )

        assert response.status_code == 302
        assert response["Location"].endswith("#devices")
        assert not SuuntoConnection.objects.exists()

    def test_signed_out_goes_to_sign_in(self, client: Client) -> None:
        response = client.get(reverse("suunto:callback"), {"code": "c"})
        assert response.status_code == 302
        assert urlsplit(response["Location"]).path == reverse("accounts:sign_in")


# ---------------------------------------------------------------------------
# suunto_disconnect
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.usefixtures("flag_on")
class TestDisconnect:
    """Revoke, delete, and answer the unconnected row."""

    def test_deletes_the_connection_and_swaps_the_row(
        self, client: Client, mock_client: Any
    ) -> None:
        connection = SuuntoConnectionFactory.create(access="acc", username="hugo.rb")
        client.force_login(connection.user)

        response = client.post(reverse("suunto:disconnect"), **HTMX)

        assert response.status_code == 200
        body = response.content.decode()
        assert 'data-testid="suunto-device-row"' in body
        assert "Not connected" in body
        assert "hugo.rb" not in body
        assert reverse("suunto:connect") in body
        mock_client.deauthorize.assert_called_once_with("acc")
        assert not SuuntoConnection.objects.exists()

    def test_only_the_readers_own_connection_goes(
        self, client: Client, mock_client: Any
    ) -> None:
        other = SuuntoConnectionFactory.create()
        client.force_login(UserFactory.create())

        response = client.post(reverse("suunto:disconnect"), **HTMX)

        assert response.status_code == 200
        assert SuuntoConnection.objects.filter(pk=other.pk).exists()
        mock_client.deauthorize.assert_not_called()

    def test_anonymous_is_403(self, client: Client) -> None:
        assert client.post(reverse("suunto:disconnect"), **HTMX).status_code == 403

    def test_non_htmx_is_400(self, client: Client) -> None:
        connection = SuuntoConnectionFactory.create()
        client.force_login(connection.user)
        assert client.post(reverse("suunto:disconnect")).status_code == 400
        assert SuuntoConnection.objects.exists()


# ---------------------------------------------------------------------------
# suunto_send
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.usefixtures("flag_on")
class TestSendGates:
    """Anonymous, non-HTMX, another reader's route, no connection, the limit."""

    def test_anonymous_is_403(self, client: Client) -> None:
        route = RouteFactory.create()
        assert client.post(_send_url(route.uuid), **HTMX).status_code == 403

    def test_non_htmx_is_400(self, client: Client, mock_client: Any) -> None:
        connection = SuuntoConnectionFactory.create()
        route = RouteFactory.create(user=connection.user)
        client.force_login(connection.user)
        assert client.post(_send_url(route.uuid)).status_code == 400
        mock_client.import_route.assert_not_called()

    def test_get_is_refused(self, client: Client) -> None:
        connection = SuuntoConnectionFactory.create()
        route = RouteFactory.create(user=connection.user)
        client.force_login(connection.user)
        assert client.get(_send_url(route.uuid), **HTMX).status_code == 405

    def test_another_readers_route_is_404(
        self, client: Client, mock_client: Any
    ) -> None:
        connection = SuuntoConnectionFactory.create()
        route = RouteFactory.create()
        client.force_login(connection.user)

        assert client.post(_send_url(route.uuid), **HTMX).status_code == 404
        mock_client.import_route.assert_not_called()

    def test_no_connection_says_connect_again(
        self, client: Client, mock_client: Any
    ) -> None:
        user = UserFactory.create()
        route = RouteFactory.create(user=user)
        client.force_login(user)

        response = client.post(_send_url(route.uuid), **HTMX)

        assert response.status_code == 200
        assert "Connect Suunto again" in response.content.decode()
        mock_client.import_route.assert_not_called()

    def test_rate_limited_says_try_again(
        self, client: Client, mock_client: Any
    ) -> None:
        connection = SuuntoConnectionFactory.create()
        route = RouteFactory.create(user=connection.user)
        client.force_login(connection.user)

        with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
            response = client.post(_send_url(route.uuid), **HTMX)

        assert response.status_code == 200
        assert "Try again" in response.content.decode()
        mock_client.import_route.assert_not_called()


@pytest.mark.django_db
@pytest.mark.usefixtures("flag_on")
class TestSendOutcomes:
    """Each outcome's toast, and what it leaves stored."""

    def test_a_send_returns_the_sent_toast(
        self, client: Client, mock_client: Any
    ) -> None:
        connection = SuuntoConnectionFactory.create(access="acc")
        route = RouteFactory.create(user=connection.user, name="Schwarzhorn")
        client.force_login(connection.user)

        response = client.post(_send_url(route.uuid), **HTMX)

        assert response.status_code == 200
        body = response.content.decode()
        assert "Sent to Suunto" in body
        assert 'data-kind="success"' in body
        assert "data-toast-timeout" in body
        # Rendered already showing: no script has to reveal it.
        toast_classes = re.search(r'data-testid="toast".*?class="([^"]*)"', body, re.S)
        assert toast_classes is not None
        assert "hidden" not in toast_classes.group(1).split()
        access, document = mock_client.import_route.call_args.args
        assert access == "acc"
        assert "<name>Schwarzhorn</name>" in document

    def test_a_failure_returns_try_again_and_keeps_the_connection(
        self, client: Client, mock_client: Any
    ) -> None:
        connection = SuuntoConnectionFactory.create()
        route = RouteFactory.create(user=connection.user)
        client.force_login(connection.user)
        mock_client.import_route.side_effect = SuuntoError("500", 500)

        response = client.post(_send_url(route.uuid), **HTMX)

        assert response.status_code == 200
        body = response.content.decode()
        assert "Not sent. Try again." in body
        assert 'data-kind="error"' in body
        assert SuuntoConnection.objects.exists()

    def test_expired_credentials_delete_the_connection_and_say_so(
        self, client: Client, mock_client: Any
    ) -> None:
        connection = SuuntoConnectionFactory.create()
        route = RouteFactory.create(user=connection.user)
        client.force_login(connection.user)
        mock_client.import_route.side_effect = SuuntoAuthExpired("401", 401)
        mock_client.refresh.side_effect = SuuntoAuthExpired("invalid_grant", 400)

        response = client.post(_send_url(route.uuid), **HTMX)

        assert response.status_code == 200
        body = response.content.decode()
        assert "Not sent. Connect Suunto again." in body
        assert f'href="{reverse("accounts:settings")}#devices"' in body
        assert not SuuntoConnection.objects.exists()


# ---------------------------------------------------------------------------
# suunto_webhook (SNOW-1652)
# ---------------------------------------------------------------------------

_SINCE = datetime(2026, 12, 12, 8, 0, tzinfo=UTC)
_SINCE_MS = int(_SINCE.timestamp() * 1000)


def _notification(
    username: str = "hugo860611",
    *,
    kind: str = "WORKOUT_CREATED",
    activity_id: int = 901,
    start_ms: int = _SINCE_MS + 3_600_000,
    key: str = "wk-1",
) -> bytes:
    """Return a webhook body as Suunto sends it."""
    return json.dumps(
        {
            "type": kind,
            "username": username,
            "workout": {
                "workoutKey": key,
                "activityId": activity_id,
                "startTime": start_ms,
            },
        }
    ).encode()


# The conftest's webhook secret (tests/conftest.py, _no_live_suunto).
_SECRET = "test-notification-secret"  # noqa: S105 - a test value, not a credential


def _sign(body: bytes, secret: str = _SECRET) -> str:
    """Return Suunto's signature for ``body``: lower-case hex HMAC-SHA256."""
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _post(client: Client, body: bytes, signature: str | None = None) -> Any:
    """POST ``body`` to the webhook, signed unless ``signature`` says otherwise."""
    headers: dict[str, str] = {}
    sig = _sign(body) if signature is None else signature
    if sig:
        headers["X-HMAC-SHA256-Signature"] = sig
    return client.post(
        reverse("suunto:webhook"),
        body,
        content_type="application/json",
        headers=headers,
    )


@pytest.fixture
def connection() -> SuuntoConnection:
    """A connection with the switch on since ``_SINCE``."""
    return SuuntoConnectionFactory.create(
        username="hugo860611", import_enabled=True, import_since=_SINCE
    )


@pytest.fixture
def enqueue() -> Any:
    """Patch the import task's enqueue, so nothing runs."""
    with patch("apps.suunto.workout_import.import_suunto_workout") as patched:
        yield patched.enqueue


@pytest.mark.django_db
class TestWebhook:
    """Suunto's workout notification."""

    def test_reverses_to_its_url(self) -> None:
        assert reverse("suunto:webhook") == "/suunto/webhook/"

    def test_a_signed_snow_workout_is_queued_once(
        self, client: Client, connection: SuuntoConnection, enqueue: Any
    ) -> None:
        response = _post(client, _notification())

        assert response.status_code == 200
        enqueue.assert_called_once_with(connection.pk, "wk-1")

    def test_an_upper_case_signature_is_accepted(
        self, client: Client, connection: SuuntoConnection, enqueue: Any
    ) -> None:
        body = _notification()
        assert _post(client, body, _sign(body).upper()).status_code == 200
        enqueue.assert_called_once()

    @pytest.mark.parametrize("signature", ["", "deadbeef", "wrong-secret"])
    def test_a_bad_or_missing_signature_is_401(
        self,
        client: Client,
        connection: SuuntoConnection,
        enqueue: Any,
        signature: str,
    ) -> None:
        body = _notification()
        if signature == "wrong-secret":
            signature = _sign(body, "another-secret")

        assert _post(client, body, signature).status_code == 401
        enqueue.assert_not_called()

    def test_a_non_ascii_signature_is_401_not_an_error(
        self, client: Client, connection: SuuntoConnection, enqueue: Any
    ) -> None:
        assert _post(client, _notification(), "caf\u00e9").status_code == 401
        enqueue.assert_not_called()

    def test_a_body_over_16_kib_is_413_before_it_is_read(
        self, client: Client, connection: SuuntoConnection, enqueue: Any
    ) -> None:
        body = _notification() + b" " * (16 * 1024)
        with patch(
            "apps.suunto.workout_import.valid_signature"
        ) as valid_signature:
            response = _post(client, body)

        assert response.status_code == 413
        valid_signature.assert_not_called()
        enqueue.assert_not_called()

    def test_a_body_of_exactly_16_kib_is_taken(
        self, client: Client, connection: SuuntoConnection, enqueue: Any
    ) -> None:
        body = _notification()
        body += b" " * (16 * 1024 - len(body))

        assert _post(client, body).status_code == 200
        enqueue.assert_called_once()

    def test_rate_limited_is_429(
        self, client: Client, connection: SuuntoConnection, enqueue: Any
    ) -> None:
        with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
            response = _post(client, _notification())

        assert response.status_code == 429
        enqueue.assert_not_called()

    def test_no_secret_set_refuses_everything(
        self,
        client: Client,
        connection: SuuntoConnection,
        enqueue: Any,
        settings: Settings,
    ) -> None:
        settings.SUUNTO_NOTIFICATION_SECRET = ""
        body = _notification()

        assert _post(client, body, _sign(body, "")).status_code == 401
        enqueue.assert_not_called()

    def test_a_signed_body_that_is_not_json_is_200_and_ignored(
        self, client: Client, enqueue: Any
    ) -> None:
        assert _post(client, b"not json").status_code == 200
        enqueue.assert_not_called()

    def test_get_is_refused(self, client: Client) -> None:
        assert client.get(reverse("suunto:webhook")).status_code == 405

    @pytest.mark.parametrize(
        "body",
        [
            _notification(kind="WORKOUT_UPDATED"),
            _notification(username="somebody-else"),
            _notification(activity_id=3),
            _notification(start_ms=_SINCE_MS - 1000),
            _notification(key="../../etc"),
        ],
        ids=["wrong type", "unknown username", "not snow", "before since", "bad key"],
    )
    def test_dropped_workouts_answer_200_and_queue_nothing(
        self,
        client: Client,
        connection: SuuntoConnection,
        enqueue: Any,
        body: bytes,
    ) -> None:
        assert _post(client, body).status_code == 200
        enqueue.assert_not_called()

    def test_one_second_after_import_since_is_queued(
        self, client: Client, connection: SuuntoConnection, enqueue: Any
    ) -> None:
        _post(client, _notification(start_ms=_SINCE_MS + 1000))
        enqueue.assert_called_once_with(connection.pk, "wk-1")

    def test_the_switch_off_queues_nothing(
        self, client: Client, connection: SuuntoConnection, enqueue: Any
    ) -> None:
        connection.import_enabled = False
        connection.save()

        assert _post(client, _notification()).status_code == 200
        enqueue.assert_not_called()

    def test_a_workout_already_in_is_not_queued_again(
        self, client: Client, connection: SuuntoConnection, enqueue: Any
    ) -> None:
        SuuntoImportedWorkoutFactory.create(user=connection.user, workout_key="wk-1")

        assert _post(client, _notification()).status_code == 200
        enqueue.assert_not_called()

    def test_it_needs_neither_flag_nor_session(
        self, client: Client, connection: SuuntoConnection, enqueue: Any
    ) -> None:
        """No request user: the endpoint is not flag-gated."""
        with override_flag(FLAG, active=False):
            assert _post(client, _notification()).status_code == 200
        enqueue.assert_called_once()


# ---------------------------------------------------------------------------
# suunto_import_toggle (SNOW-1652)
# ---------------------------------------------------------------------------

IMPORT_FLAG = "suunto_workout_import"


@pytest.mark.django_db
@pytest.mark.usefixtures("flag_on")
class TestImportToggle:
    """The "Bring in my tours" switch under the Settings row."""

    def _url(self) -> str:
        return reverse("suunto:import_toggle")

    def test_reverses_under_partials(self) -> None:
        assert self._url() == "/suunto/partials/import/"

    @override_flag(IMPORT_FLAG, active=True)
    def test_a_plain_request_is_400(self, client: Client) -> None:
        client.force_login(SuuntoConnectionFactory.create().user)
        assert client.post(self._url()).status_code == 400

    @override_flag(IMPORT_FLAG, active=True)
    def test_anonymous_is_403(self, client: Client) -> None:
        assert client.post(self._url(), **HTMX).status_code == 403

    @override_flag(IMPORT_FLAG, active=False)
    def test_the_import_flag_off_is_404(self, client: Client) -> None:
        connection = SuuntoConnectionFactory.create(import_enabled=True)
        client.force_login(connection.user)

        assert client.post(self._url(), **HTMX).status_code == 404
        connection.refresh_from_db()
        assert connection.import_enabled is True

    @override_flag(IMPORT_FLAG, active=True)
    def test_the_route_flag_off_is_404(self, client: Client) -> None:
        connection = SuuntoConnectionFactory.create(import_enabled=True)
        client.force_login(connection.user)
        with override_flag(FLAG, active=False):
            assert client.post(self._url(), **HTMX).status_code == 404

    @override_flag(IMPORT_FLAG, active=True)
    def test_off_then_on_and_the_row_says_so(self, client: Client) -> None:
        connection = SuuntoConnectionFactory.create(
            import_enabled=True, import_since=_SINCE
        )
        client.force_login(connection.user)

        off = client.post(self._url(), {}, **HTMX)
        assert SuuntoConnection.objects.get(pk=connection.pk).import_enabled is False
        assert 'data-testid="suunto-import-row"' in off.content.decode()
        assert " checked" not in off.content.decode()

        on = client.post(self._url(), {"import_enabled": "on"}, **HTMX)
        connection.refresh_from_db()
        assert connection.import_enabled is True
        assert connection.import_since is not None
        assert connection.import_since > _SINCE
        assert re.search(
            r'id="suunto-import-switch"[^>]*checked', on.content.decode(), re.S
        )

    @override_flag(IMPORT_FLAG, active=True)
    def test_the_last_import_line(self, client: Client) -> None:
        connection = SuuntoConnectionFactory.create(
            import_enabled=True,
            last_imported_at=datetime(2026, 12, 12, 12, 5, tzinfo=UTC),
        )
        client.force_login(connection.user)

        body = client.post(
            self._url(), {"import_enabled": "on"}, **HTMX
        ).content.decode()

        assert "Last: Sat 12 Dec, 13:05" in body

    @override_flag(IMPORT_FLAG, active=True)
    def test_the_last_import_line_is_in_the_accounts_zone(
        self, client: Client
    ) -> None:
        account = AccountFactory.create(time_zone="Europe/London")
        SuuntoConnectionFactory.create(
            user=account.user,
            import_enabled=True,
            last_imported_at=datetime(2026, 12, 12, 12, 5, tzinfo=UTC),
        )
        client.force_login(account.user)

        body = client.post(
            self._url(), {"import_enabled": "on"}, **HTMX
        ).content.decode()

        assert "Last: Sat 12 Dec, 12:05" in body

    @override_flag(IMPORT_FLAG, active=True)
    def test_nothing_imported_yet(self, client: Client) -> None:
        connection = SuuntoConnectionFactory.create(import_enabled=True)
        client.force_login(connection.user)

        body = client.post(
            self._url(), {"import_enabled": "on"}, **HTMX
        ).content.decode()

        assert "No tours yet" in body

    @override_flag(IMPORT_FLAG, active=True)
    def test_disconnect_answers_no_switch(
        self, client: Client, mock_client: Any
    ) -> None:
        connection = SuuntoConnectionFactory.create(import_enabled=True)
        client.force_login(connection.user)

        body = client.post(reverse("suunto:disconnect"), **HTMX).content.decode()

        assert "suunto-import-row" not in body
        assert 'data-testid="suunto-devices"' in body
