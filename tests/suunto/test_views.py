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

SNOW-1670, Import old trips: the Settings row links to it with the
switch on or off. suunto_older renders rows grouped by month with
day-first titles, figures and sport, a workout already in disabled with
"✓ In Snowdesk", an empty window's line with Show older kept; 404 with
either flag off, sign-in when anonymous, Settings when unconnected or
when Suunto refuses the sign-in, and an error line on a Suunto failure.
suunto_older_page is 400 without HTMX or with a junk until, returns the
next window, keeps the button past an empty year and drops it at
OLDER_FLOOR. suunto_older_import drops forged, other readers' and
expired tokens, refuses more than 50, skips keys already in as a live
trip, queues the rest and redirects with ?importing=n.

SNOW-1717, a row's route: the page carries the basemap catalogue, the
default's key and the map's scripts, and a chevron on every row, one
already in Snowdesk included. suunto_older_route is 400 without HTMX or
for a bad or expired token and 404 with either flag off; a track answers
its payload with legs and bounds and no slope, no track "No route
recorded", an unreadable file and a Suunto failure the error line;
a refused sign-in or no connection answers HX-Redirect to Settings; an
open breaker and a rate-limited request answer the error line and call
nothing; a second look is served from the cache.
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
from django.core.signing import TimestampSigner
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from freezegun import freeze_time
from pytest_django.fixtures import Settings
from waffle.testutils import override_flag

from apps.core.command_tasks import back_off
from apps.suunto import workout_import
from apps.suunto.client import SuuntoAuthExpired, SuuntoError, SuuntoTokens
from apps.suunto.models import SuuntoConnection, SuuntoImportedWorkout
from tests.factories import AccountFactory, RouteFactory, UserFactory
from tests.routes.fit_files import fit_activity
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
    """Patch the client class the views, the service and the import build."""
    instance = MagicMock()
    instance.authorize_url.return_value = "https://suunto.test/oauth/authorize?x=1"
    instance.exchange_code.return_value = _tokens()
    instance.import_route.return_value = {"id": "r1"}
    with (
        patch("apps.suunto.views.SuuntoClient", return_value=instance),
        patch("apps.suunto.services.SuuntoClient", return_value=instance),
        patch("apps.suunto.workout_import.SuuntoClient", return_value=instance),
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
        with patch("apps.suunto.workout_import.valid_signature") as valid_signature:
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
    """The "Import new trips" switch under the Settings row."""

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
    def test_the_last_import_line_is_in_the_accounts_zone(self, client: Client) -> None:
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

        assert "No trips yet" in body

    @override_flag(IMPORT_FLAG, active=True)
    def test_disconnect_answers_no_switch(
        self, client: Client, mock_client: Any
    ) -> None:
        connection = SuuntoConnectionFactory.create(import_enabled=True)
        client.force_login(connection.user)

        body = client.post(reverse("suunto:disconnect"), **HTMX).content.decode()

        assert "suunto-import-row" not in body
        assert 'data-testid="suunto-devices"' in body


# ---------------------------------------------------------------------------
# SNOW-1670: Import old trips
# ---------------------------------------------------------------------------

_NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
_NOW_MS = int(_NOW.timestamp() * 1000)


def _listed(
    key: str, started_at: datetime, activity_id: int = 901, **extra: Any
) -> dict[str, Any]:
    """Return one item of Suunto's workout list."""
    return {
        "workoutKey": key,
        "activityId": activity_id,
        "startTime": int(started_at.timestamp() * 1000),
        **extra,
    }


def _tokens_in(body: str) -> list[str]:
    """Return the tick boxes' values on a rendered page."""
    return re.findall(r'name="workout"\s+value="([^"]+)"', body)


@pytest.fixture
def both_flags() -> Any:
    """Turn both Suunto flags on."""
    with override_flag(FLAG, active=True), override_flag(IMPORT_FLAG, active=True):
        yield


@pytest.fixture
def frozen() -> Any:
    """Hold the clock at Sunday 13 Dec 2026, noon UTC."""
    with freeze_time(_NOW):
        yield


@pytest.mark.django_db
@pytest.mark.usefixtures("both_flags", "frozen")
class TestDevicesRowOlderLink:
    """The "Import old trips · Choose →" row under the switch."""

    @pytest.mark.parametrize("enabled", [True, False])
    def test_shown_with_the_switch_on_or_off(
        self, client: Client, enabled: bool
    ) -> None:
        connection = SuuntoConnectionFactory.create(import_enabled=enabled)
        client.force_login(connection.user)
        data = {"import_enabled": "on"} if enabled else {}

        body = client.post(
            reverse("suunto:import_toggle"), data, **HTMX
        ).content.decode()

        assert "Import new trips" in body
        assert "Import old trips" in body
        assert "Choose →" in body
        assert f'href="{reverse("suunto:older")}"' in body


@pytest.mark.django_db
@pytest.mark.usefixtures("both_flags", "frozen")
class TestOlderPage:
    """The list page: twelve months of snow workouts, by month."""

    def _url(self) -> str:
        return reverse("suunto:older")

    def test_reverses_to_its_url(self) -> None:
        assert self._url() == "/suunto/older/"

    def test_rows_grouped_by_month_day_first_with_figures(
        self, client: Client, mock_client: Any, settings: Settings
    ) -> None:
        settings.SUUNTO_WORKOUT_ACTIVITY_IDS = [31, 13, 110]
        connection = SuuntoConnectionFactory.create(access="live")
        client.force_login(connection.user)
        mock_client.list_workouts.return_value = [
            _listed(
                "mar",
                datetime(2026, 3, 21, 8, tzinfo=UTC),
                activity_id=110,
                totalDistance=11400,
            ),
            _listed(
                "dec",
                datetime(2026, 12, 6, 8, tzinfo=UTC),
                activity_id=13,
                totalDistance=14200.0,
                totalAscent=1610.4,
                totalTime=21900,
            ),
            _listed("run", datetime(2026, 12, 7, 8, tzinfo=UTC), activity_id=3),
        ]

        response = client.get(self._url())

        assert response.status_code == 200
        body = response.content.decode()
        assert "December 2026" in body
        assert "March 2026" in body
        assert body.index("December 2026") < body.index("Sun 6 Dec")
        assert body.index("Sun 6 Dec") < body.index("March 2026")
        assert body.index("March 2026") < body.index("Sat 21 Mar")
        assert "14.2km · 1610m ↑ · 6h05m" in body
        assert "Downhill skiing" in body
        assert "Splitboarding" in body
        assert body.count('data-testid="suunto-older-row"') == 2
        assert len(_tokens_in(body)) == 2
        assert "js/htmx" in body
        assert "js/suunto_older.js" in body
        assert 'id="suunto-older-strings-template"' in body
        args = mock_client.list_workouts.call_args
        assert args.args[0] == "live"
        assert args.args[1:] == (_NOW - timedelta(days=365), _NOW)

    def test_a_workout_already_in_is_disabled(
        self, client: Client, mock_client: Any
    ) -> None:
        connection = SuuntoConnectionFactory.create()
        SuuntoImportedWorkoutFactory.create(user=connection.user, workout_key="in")
        client.force_login(connection.user)
        mock_client.list_workouts.return_value = [
            _listed("in", datetime(2026, 12, 12, 8, tzinfo=UTC)),
            _listed("out", datetime(2026, 12, 5, 8, tzinfo=UTC)),
        ]

        body = client.get(self._url()).content.decode()

        assert body.count("✓ In Snowdesk") == 1
        boxes = re.findall(r'<input\s+type="checkbox"\s+name="workout"[^>]*>', body)
        assert len(boxes) == 2
        assert ["disabled" in box for box in boxes] == [True, False]

    def test_an_empty_window_says_so_and_keeps_show_older(
        self, client: Client, mock_client: Any
    ) -> None:
        client.force_login(SuuntoConnectionFactory.create().user)
        mock_client.list_workouts.return_value = []

        body = client.get(self._url()).content.decode()

        assert "No snow trips from Dec 2025 to Dec 2026" in body
        next_until = int((_NOW - timedelta(days=365)).timestamp() * 1000)
        assert f"?until={next_until}" in body

    def test_the_flag_off_is_404(self, client: Client) -> None:
        client.force_login(SuuntoConnectionFactory.create().user)
        with override_flag(IMPORT_FLAG, active=False):
            assert client.get(self._url()).status_code == 404
        with override_flag(FLAG, active=False):
            assert client.get(self._url()).status_code == 404

    def test_anonymous_goes_to_sign_in(self, client: Client) -> None:
        response = client.get(self._url())

        assert response.status_code == 302
        assert response["Location"].startswith(reverse("accounts:sign_in"))
        assert parse_qs(urlsplit(response["Location"]).query)["next"] == [self._url()]

    def test_not_connected_goes_to_settings(self, client: Client) -> None:
        client.force_login(UserFactory.create())

        response = client.get(self._url())

        assert response.status_code == 302
        assert response["Location"] == f"{reverse('accounts:settings')}#devices"

    def test_a_suunto_failure_renders_the_error_line(
        self, client: Client, mock_client: Any
    ) -> None:
        client.force_login(SuuntoConnectionFactory.create().user)
        mock_client.list_workouts.side_effect = SuuntoError("down", 503)

        response = client.get(self._url())

        assert response.status_code == 200
        assert 'data-testid="suunto-older-error"' in response.content.decode()

    def test_rate_limited_renders_the_error_line_without_calling_suunto(
        self, client: Client, mock_client: Any
    ) -> None:
        client.force_login(SuuntoConnectionFactory.create().user)

        with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
            response = client.get(self._url())

        assert response.status_code == 200
        assert 'data-testid="suunto-older-error"' in response.content.decode()
        mock_client.list_workouts.assert_not_called()

    def test_a_refused_sign_in_goes_to_settings(
        self, client: Client, mock_client: Any
    ) -> None:
        connection = SuuntoConnectionFactory.create()
        client.force_login(connection.user)
        mock_client.list_workouts.side_effect = SuuntoAuthExpired("401", 401)
        mock_client.refresh.side_effect = SuuntoAuthExpired("refused", 400)

        response = client.get(self._url())

        assert response.status_code == 302
        assert response["Location"] == f"{reverse('accounts:settings')}#devices"
        assert not SuuntoConnection.objects.filter(pk=connection.pk).exists()


@pytest.mark.django_db
@pytest.mark.usefixtures("both_flags", "frozen")
class TestOlderShowOlder:
    """The "Show older" fragment: the next twelve months, by htmx."""

    def _url(self, until: int | str) -> str:
        return f"{reverse('suunto:older_page')}?until={until}"

    def test_reverses_under_partials(self) -> None:
        assert reverse("suunto:older_page") == "/suunto/partials/older/"

    def test_a_plain_request_is_400(self, client: Client) -> None:
        client.force_login(SuuntoConnectionFactory.create().user)
        assert client.get(self._url(_NOW_MS)).status_code == 400

    @pytest.mark.parametrize(
        "until", ["", "soon", str(_NOW_MS + 60_000), "1262304000000", "-5"]
    )
    def test_a_junk_or_out_of_range_until_is_400(
        self, client: Client, mock_client: Any, until: str
    ) -> None:
        client.force_login(SuuntoConnectionFactory.create().user)
        assert client.get(self._url(until), **HTMX).status_code == 400
        mock_client.list_workouts.assert_not_called()

    def test_returns_the_next_window(self, client: Client, mock_client: Any) -> None:
        client.force_login(SuuntoConnectionFactory.create().user)
        until = _NOW - timedelta(days=365)
        mock_client.list_workouts.return_value = [
            _listed("old", datetime(2025, 2, 14, 8, tzinfo=UTC)),
        ]

        response = client.get(self._url(int(until.timestamp() * 1000)), **HTMX)

        assert response.status_code == 200
        body = response.content.decode()
        assert "February 2025" in body
        assert "Fri 14 Feb" in body
        assert "<html" not in body
        args = mock_client.list_workouts.call_args.args
        assert args[1:] == (until - timedelta(days=365), until)
        next_until = int((until - timedelta(days=365)).timestamp() * 1000)
        assert f"?until={next_until}" in body

    def test_an_empty_year_keeps_the_button_and_the_next_reaches_beyond(
        self, client: Client, mock_client: Any
    ) -> None:
        client.force_login(SuuntoConnectionFactory.create().user)
        first = _NOW - timedelta(days=365)
        mock_client.list_workouts.return_value = []

        empty = client.get(self._url(int(first.timestamp() * 1000)), **HTMX)

        body = empty.content.decode()
        assert "No snow trips from Dec 2024 to Dec 2025" in body
        found = re.search(r"\?until=(\d+)", body)
        assert found is not None
        mock_client.list_workouts.return_value = [
            _listed("older", datetime(2024, 3, 2, 8, tzinfo=UTC)),
        ]

        beyond = client.get(self._url(found.group(1)), **HTMX).content.decode()

        assert "Sat 2 Mar" in beyond

    def test_the_button_goes_at_the_floor(
        self, client: Client, mock_client: Any
    ) -> None:
        client.force_login(SuuntoConnectionFactory.create().user)
        mock_client.list_workouts.return_value = []
        until = datetime(2010, 6, 1, tzinfo=UTC)

        body = client.get(
            self._url(int(until.timestamp() * 1000)), **HTMX
        ).content.decode()

        assert "No snow trips from Jan 2010 to Jun 2010" in body
        assert 'data-testid="suunto-older-more"' not in body
        assert mock_client.list_workouts.call_args.args[1] == datetime(
            2010, 1, 1, tzinfo=UTC
        )

    def test_a_suunto_failure_offers_the_same_window_again(
        self, client: Client, mock_client: Any
    ) -> None:
        client.force_login(SuuntoConnectionFactory.create().user)
        mock_client.list_workouts.side_effect = SuuntoError("down", 503)
        until = _NOW_MS - 1000

        body = client.get(self._url(until), **HTMX).content.decode()

        assert 'data-testid="suunto-older-error"' in body
        assert f"?until={until}" in body

    def test_rate_limited_offers_the_same_window_without_calling_suunto(
        self, client: Client, mock_client: Any
    ) -> None:
        client.force_login(SuuntoConnectionFactory.create().user)
        until = _NOW_MS - 1000

        with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
            body = client.get(self._url(until), **HTMX).content.decode()

        assert 'data-testid="suunto-older-error"' in body
        assert f"?until={until}" in body
        mock_client.list_workouts.assert_not_called()

    def test_a_refused_sign_in_redirects_htmx_to_settings(
        self, client: Client, mock_client: Any
    ) -> None:
        client.force_login(SuuntoConnectionFactory.create().user)
        mock_client.list_workouts.side_effect = SuuntoAuthExpired("401", 401)
        mock_client.refresh.side_effect = SuuntoAuthExpired("refused", 400)

        response = client.get(self._url(_NOW_MS), **HTMX)

        assert response["HX-Redirect"] == f"{reverse('accounts:settings')}#devices"

    def test_not_connected_redirects_htmx_to_settings(self, client: Client) -> None:
        client.force_login(UserFactory.create())

        response = client.get(self._url(_NOW_MS), **HTMX)

        assert response["HX-Redirect"] == f"{reverse('accounts:settings')}#devices"


@pytest.mark.django_db
@pytest.mark.usefixtures("both_flags", "frozen")
class TestOlderImport:
    """The "Import N" post: signed keys only, then on to Your trips."""

    def _url(self) -> str:
        return reverse("suunto:older_import")

    def _tokens(self, client: Client, mock_client: Any, keys: list[str]) -> list[str]:
        """Render the page listing ``keys`` and return its tick box values."""
        mock_client.list_workouts.return_value = [
            _listed(key, _NOW - timedelta(days=index + 1))
            for index, key in enumerate(keys)
        ]
        return _tokens_in(client.get(reverse("suunto:older")).content.decode())

    def test_queues_the_chosen_and_lands_on_trips(
        self, client: Client, mock_client: Any
    ) -> None:
        connection = SuuntoConnectionFactory.create()
        client.force_login(connection.user)
        tokens = self._tokens(client, mock_client, ["a", "b"])

        with patch("apps.suunto.views.workout_import.queue_chosen") as queue:
            response = client.post(self._url(), {"workout": [*tokens, tokens[0]]})

        assert response.status_code == 302
        assert response["Location"] == f"{reverse('trips:list')}?importing=2"
        queue.assert_called_once_with(connection.pk, ["a", "b"])

    def test_forged_and_other_readers_tokens_are_dropped(
        self, client: Client, mock_client: Any
    ) -> None:
        other = SuuntoConnectionFactory.create()
        client.force_login(other.user)
        theirs = self._tokens(client, mock_client, ["theirs"])
        connection = SuuntoConnectionFactory.create()
        client.force_login(connection.user)
        mine = self._tokens(client, mock_client, ["mine"])

        with patch("apps.suunto.views.workout_import.queue_chosen") as queue:
            response = client.post(
                self._url(), {"workout": [*theirs, "forged:abc:def", *mine]}
            )

        assert response["Location"] == f"{reverse('trips:list')}?importing=1"
        queue.assert_called_once_with(connection.pk, ["mine"])

    def test_an_expired_token_is_dropped(
        self, client: Client, mock_client: Any
    ) -> None:
        client.force_login(SuuntoConnectionFactory.create().user)
        tokens = self._tokens(client, mock_client, ["a"])

        with (
            freeze_time(_NOW + timedelta(days=2)),
            patch("apps.suunto.views.workout_import.queue_chosen") as queue,
        ):
            response = client.post(self._url(), {"workout": tokens})

        assert response["Location"] == reverse("suunto:older")
        queue.assert_not_called()

    def test_more_than_fifty_is_400(self, client: Client) -> None:
        client.force_login(SuuntoConnectionFactory.create().user)

        with patch("apps.suunto.views.workout_import.queue_chosen") as queue:
            response = client.post(self._url(), {"workout": ["x"] * 51})

        assert response.status_code == 400
        queue.assert_not_called()

    def test_a_key_already_in_is_skipped_a_deleted_one_is_not(
        self, client: Client, mock_client: Any
    ) -> None:
        connection = SuuntoConnectionFactory.create()
        client.force_login(connection.user)
        tokens = self._tokens(client, mock_client, ["live", "deleted", "new"])
        SuuntoImportedWorkoutFactory.create(user=connection.user, workout_key="live")
        SuuntoImportedWorkoutFactory.create(
            user=connection.user, workout_key="deleted", trip=None
        )

        with patch("apps.suunto.views.workout_import.queue_chosen") as queue:
            response = client.post(self._url(), {"workout": tokens})

        assert response["Location"] == f"{reverse('trips:list')}?importing=2"
        queue.assert_called_once_with(connection.pk, ["deleted", "new"])

    def test_the_chosen_workouts_arrive_as_trips(
        self, client: Client, mock_client: Any
    ) -> None:
        """End to end, the task inline: a chosen workout becomes a tour."""
        connection = SuuntoConnectionFactory.create(import_enabled=False)
        client.force_login(connection.user)
        tokens = self._tokens(client, mock_client, ["a"])
        workout_client = MagicMock()
        workout_client.export_fit.return_value = fit_activity(
            [(7.0, 46.0 + i * 0.01, 1000.0 + i * 50, i * 1200) for i in range(4)],
            start=datetime(2026, 3, 1, 9, tzinfo=UTC),
        )

        with patch(
            "apps.suunto.workout_import.SuuntoClient", return_value=workout_client
        ):
            client.post(self._url(), {"workout": tokens})

        row = SuuntoImportedWorkout.objects.get(workout_key="a")
        assert row.trip is not None
        assert row.trip.created_by_id == connection.user_id

    def test_gates(self, client: Client) -> None:
        anonymous = client.post(self._url(), {"workout": ["x"]})
        assert anonymous["Location"].startswith(reverse("accounts:sign_in"))

        client.force_login(UserFactory.create())
        unconnected = client.post(self._url(), {"workout": ["x"]})
        assert unconnected["Location"] == f"{reverse('accounts:settings')}#devices"

        with override_flag(IMPORT_FLAG, active=False):
            assert client.post(self._url()).status_code == 404

    def test_get_is_refused(self, client: Client) -> None:
        client.force_login(SuuntoConnectionFactory.create().user)
        assert client.get(self._url()).status_code == 405


@pytest.mark.django_db
@pytest.mark.usefixtures("both_flags", "frozen")
class TestOlderRoute:
    """A row's chevron: one workout's route, for the map (SNOW-1717)."""

    _TRACK = fit_activity(
        [(7.0, 46.0 + i * 0.01, 1000.0 + i * 50, i * 1200) for i in range(4)]
    )

    @pytest.fixture
    def connection(self, client: Client) -> SuuntoConnection:
        """A signed-in reader's connection."""
        connection = SuuntoConnectionFactory.create()
        client.force_login(connection.user)
        return connection

    def _get(self, client: Client, connection: SuuntoConnection, **headers: Any) -> Any:
        """Open the workout ``wk-1`` with the token its row would carry."""
        signer = TimestampSigner(salt=f"suunto-older:{connection.user_id}")
        return client.get(
            reverse("suunto:older_route"),
            {"workout": signer.sign("wk-1")},
            **(headers or HTMX),
        )

    def test_reverses_under_partials(self) -> None:
        assert reverse("suunto:older_route") == "/suunto/partials/older/route/"

    def test_the_page_carries_the_basemaps_and_the_map_scripts(
        self,
        client: Client,
        mock_client: Any,
        connection: SuuntoConnection,
        settings: Settings,
    ) -> None:
        mock_client.list_workouts.return_value = []

        body = client.get(reverse("suunto:older")).content.decode()

        found = re.search(r'<script id="trip-basemaps"[^>]*>(.*?)</script>', body)
        assert found is not None
        assert json.loads(found.group(1)) == settings.BASEMAP_STYLES
        assert f'data-default-basemap-key="{settings.BASEMAP}"' in body
        assert "css/maplibre-gl.css" in body
        for name in (
            "maplibre-gl.min",
            "trip_map",
            "suunto_older_route_core",
            "suunto_older_route",
        ):
            assert len(re.findall(rf"js/{name}(?:\.\w+)?\.js", body)) == 1, name

    def test_every_row_has_a_chevron_that_opens_its_own_route(
        self, client: Client, mock_client: Any, connection: SuuntoConnection
    ) -> None:
        SuuntoImportedWorkoutFactory.create(user=connection.user, workout_key="wk-in")
        mock_client.list_workouts.return_value = [
            _listed("wk-in", datetime(2026, 12, 12, 8, tzinfo=UTC)),
            _listed("wk-1", datetime(2026, 12, 5, 8, tzinfo=UTC)),
        ]
        mock_client.export_fit.return_value = self._TRACK

        body = client.get(reverse("suunto:older")).content.decode()

        assert body.count("✓ In Snowdesk") == 1
        urls = re.findall(r'hx-get="(/suunto/partials/older/route/[^"]*)"', body)
        assert len(urls) == 2
        # TimestampSigner's own colons are escaped.
        assert all(":" not in url for url in urls)
        for key in ("wk-in", "wk-1"):
            assert f'aria-controls="suunto-older-route-{key}"' in body
            assert f'id="suunto-older-route-{key}"' in body
        assert "suunto-older-map" in client.get(urls[0], **HTMX).content.decode()
        assert mock_client.export_fit.call_args.args[1] == "wk-in"

    def test_a_plain_request_is_400(
        self, client: Client, mock_client: Any, connection: SuuntoConnection
    ) -> None:
        assert self._get(client, connection, HTTP_ACCEPT="*/*").status_code == 400

    @pytest.mark.parametrize("flag", [FLAG, IMPORT_FLAG])
    def test_either_flag_off_is_404(
        self, client: Client, connection: SuuntoConnection, flag: str
    ) -> None:
        with override_flag(flag, active=False):
            assert self._get(client, connection).status_code == 404

    @pytest.mark.parametrize("value", ["", "wk-1", "wk-1:forged:token"])
    def test_a_bad_token_is_400(
        self,
        client: Client,
        mock_client: Any,
        connection: SuuntoConnection,
        value: str,
    ) -> None:
        response = client.get(reverse("suunto:older_route"), {"workout": value}, **HTMX)
        assert response.status_code == 400
        mock_client.export_fit.assert_not_called()

    def test_another_readers_token_is_400(
        self, client: Client, mock_client: Any, connection: SuuntoConnection
    ) -> None:
        other = SuuntoConnectionFactory.create()
        assert self._get(client, other).status_code == 400
        mock_client.export_fit.assert_not_called()

    def test_an_expired_token_is_400(
        self, client: Client, mock_client: Any, connection: SuuntoConnection
    ) -> None:
        signer = TimestampSigner(salt=f"suunto-older:{connection.user_id}")
        with freeze_time(_NOW - timedelta(hours=25)):
            value = signer.sign("wk-1")

        response = client.get(reverse("suunto:older_route"), {"workout": value}, **HTMX)

        assert response.status_code == 400
        mock_client.export_fit.assert_not_called()

    def test_a_track_renders_its_payload(
        self, client: Client, mock_client: Any, connection: SuuntoConnection
    ) -> None:
        mock_client.export_fit.return_value = self._TRACK

        response = self._get(client, connection)

        assert response.status_code == 200
        body = response.content.decode()
        assert "<html" not in body
        assert 'data-testid="suunto-older-map"' in body
        assert re.search(r'id="suunto-older-route-blank"\s+hidden', body)
        found = re.search(
            r'<script id="suunto-older-route-payload"[^>]*>(.*?)</script>', body
        )
        assert found is not None
        payload = json.loads(found.group(1))
        assert payload["bounds"] == pytest.approx([7.0, 46.0, 7.0, 46.03], abs=1e-5)
        assert len(payload["route"]["geometry"]["coordinates"]) >= 2
        assert payload["route"]["properties"]["legs"][0]["climbing"] is True
        assert "slope" not in payload["route"]["properties"]
        assert not SuuntoImportedWorkout.objects.exists()

    def test_no_track_says_so(
        self, client: Client, mock_client: Any, connection: SuuntoConnection
    ) -> None:
        mock_client.export_fit.return_value = fit_activity([], no_position=True)

        body = self._get(client, connection).content.decode()

        assert "No route recorded" in body
        assert "suunto-older-map" not in body

    @pytest.mark.parametrize(
        "export",
        [
            {"return_value": b"not a FIT file"},
            {"side_effect": SuuntoError("down", 503)},
        ],
        ids=["unreadable file", "Suunto failed"],
    )
    def test_a_failure_renders_the_error_line(
        self,
        client: Client,
        mock_client: Any,
        connection: SuuntoConnection,
        export: dict[str, Any],
    ) -> None:
        mock_client.export_fit.configure_mock(**export)

        response = self._get(client, connection)

        assert response.status_code == 200
        body = response.content.decode()
        assert 'data-testid="suunto-older-route-error"' in body
        assert "Suunto didn't answer. Try again in a minute." in body

    def test_a_refused_sign_in_redirects_htmx_to_settings(
        self, client: Client, mock_client: Any, connection: SuuntoConnection
    ) -> None:
        mock_client.export_fit.side_effect = SuuntoAuthExpired("401", 401)
        mock_client.refresh.side_effect = SuuntoAuthExpired("refused", 400)

        response = self._get(client, connection)

        assert response.status_code == 204
        assert response["HX-Redirect"] == f"{reverse('accounts:settings')}#devices"

    def test_not_connected_redirects_htmx_to_settings(
        self, client: Client, connection: SuuntoConnection
    ) -> None:
        connection.delete()

        response = self._get(client, connection)

        assert response.status_code == 204
        assert response["HX-Redirect"] == f"{reverse('accounts:settings')}#devices"

    def test_an_open_breaker_renders_the_error_line_and_calls_nothing(
        self, client: Client, mock_client: Any, connection: SuuntoConnection
    ) -> None:
        back_off(workout_import.SUUNTO, 60)

        body = self._get(client, connection).content.decode()

        assert 'data-testid="suunto-older-route-error"' in body
        mock_client.export_fit.assert_not_called()

    def test_rate_limited_renders_the_error_line_and_calls_nothing(
        self, client: Client, mock_client: Any, connection: SuuntoConnection
    ) -> None:
        with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
            body = self._get(client, connection).content.decode()

        assert 'data-testid="suunto-older-route-error"' in body
        mock_client.export_fit.assert_not_called()

    def test_a_second_look_is_served_from_the_cache(
        self, client: Client, mock_client: Any, connection: SuuntoConnection
    ) -> None:
        mock_client.export_fit.return_value = self._TRACK

        first = self._get(client, connection).content
        assert self._get(client, connection).content == first

        mock_client.export_fit.assert_called_once()
