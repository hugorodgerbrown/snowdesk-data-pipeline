"""
apps/suunto/client.py — Talking to Suunto's partner API over HTTPS (SNOW-1535).

``SuuntoClient`` is Snowdesk acting as an OAuth 2 CLIENT of Suunto: it
builds the consent URL a reader is sent to, exchanges the code Suunto sends
back for tokens, refreshes them, revokes them, uploads a route, and
(SNOW-1652) lists a reader's workouts and downloads one as FIT.

Two hosts, which is Suunto's arrangement rather than ours:

* ``SUUNTO_AUTH_BASE_URL`` (cloudapi-oauth.suunto.com) serves
  ``/oauth/authorize``, ``/oauth/token`` and ``/oauth/deauthorize``. The
  token endpoint takes the client id and secret as HTTP Basic auth and a
  form-encoded body.
* ``SUUNTO_API_BASE_URL`` (cloudapi.suunto.com) serves the data APIs. Every
  call there carries the reader's bearer token and our API Management
  subscription key (``Ocp-Apim-Subscription-Key``).

A route is imported with ``POST /v2/route/import``, whose body is the GPX
document itself (``application/gpx+xml``). Import always creates a new
route in the reader's Suunto library; sending the same route twice gives
them two copies, which the scope accepts.

A workout is listed with ``GET /v3/workouts`` (start-time window, paged by
``offset``; the answer is the envelope ``{"error", "payload",
"metadata"}``, and a non-null ``error`` is a failure) and downloaded with
``GET /v3/workouts/{key}/fit``. Both carry the same two headers as the
route import.

Errors are two exceptions: ``SuuntoAuthExpired`` for a 401 — the reader's
tokens are no longer accepted, which the caller answers by refreshing or by
asking them to connect again — and ``SuuntoError`` for everything else,
including a timeout or a refused connection. A non-2xx body is logged at
warning, truncated; a token never is.

Plain ``requests`` with a module-level timeout, as every other outbound
call in the project (``apps/data_feed/client.py``).
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode

import requests
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

# Seconds. The send runs on the request path with the reader waiting, and a
# route upload is one small document, so a slow Suunto is reported as a
# failure the reader can retry rather than held open.
REQUEST_TIMEOUT = 15

# How much of a refused response body goes into the log.
_LOGGED_BODY_CHARS = 500

# Used when Suunto's token response gives neither ``expires_in`` nor a
# readable ``exp``: short, so the next send refreshes rather than trusting
# a token for longer than it may live.
_FALLBACK_LIFETIME = timedelta(minutes=5)


class SuuntoError(Exception):
    """Suunto refused a call, failed, or could not be reached.

    Attributes:
        status_code: Suunto's HTTP status, or None when there was no answer
            (a timeout or a connection failure).

    """

    def __init__(self, message: str, status_code: int | None = None) -> None:
        """Create the error.

        Args:
            message: What failed.
            status_code: Suunto's HTTP status, if it answered.

        """
        super().__init__(message)
        self.status_code = status_code


class SuuntoAuthExpired(SuuntoError):
    """Suunto answered 401: the reader's tokens are no longer accepted."""


@dataclass(frozen=True)
class SuuntoTokens:
    """What a token exchange or refresh returns.

    Attributes:
        access_token: The bearer token for API calls.
        refresh_token: The token that renews it.
        expires_at: When the access token stops working, timezone-aware.
        username: The Suunto account's username, or "" when Suunto did not
            say.

    """

    access_token: str
    refresh_token: str
    expires_at: datetime
    username: str


def _jwt_claims(token: str) -> dict[str, Any]:
    """Return a JWT's payload claims, read WITHOUT verifying the signature.

    Used only to read the expiry and the username of a token Suunto has
    just handed us over TLS; nothing is authorised on the strength of it.

    Args:
        token: A JWT, or any other string.

    Returns:
        The claims, or an empty dict when ``token`` is not a readable JWT.

    """
    parts = token.split(".")
    if len(parts) != 3:
        return {}
    payload = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload))
    except binascii.Error, ValueError:
        return {}
    return claims if isinstance(claims, dict) else {}


def _tokens_from(
    payload: dict[str, Any], *, refresh_fallback: str = ""
) -> SuuntoTokens:
    """Build ``SuuntoTokens`` from a token endpoint's JSON answer.

    Args:
        payload: The decoded body.
        refresh_fallback: The refresh token to keep when a refresh answer
            does not issue a new one.

    Returns:
        The tokens.

    Raises:
        SuuntoError: The answer carries no access token.

    """
    access = payload.get("access_token")
    if not isinstance(access, str) or not access:
        raise SuuntoError("Suunto's token answer carried no access token.")
    refresh = payload.get("refresh_token") or refresh_fallback
    claims = _jwt_claims(access)

    now = timezone.now()
    expires_in = payload.get("expires_in")
    if isinstance(expires_in, int | float) and expires_in > 0:
        expires_at = now + timedelta(seconds=float(expires_in))
    elif isinstance(claims.get("exp"), int | float):
        expires_at = datetime.fromtimestamp(float(claims["exp"]), tz=UTC)
    else:
        expires_at = now + _FALLBACK_LIFETIME

    username = payload.get("user") or claims.get("user") or ""
    return SuuntoTokens(
        access_token=access,
        refresh_token=str(refresh),
        expires_at=expires_at,
        username=str(username),
    )


class SuuntoClient:
    """Calls Suunto's OAuth and route APIs with the configured credentials."""

    def __init__(self, session: requests.Session | None = None) -> None:
        """Create a client.

        Args:
            session: The HTTP session to send with; a new one by default.
                Tests pass a mock.

        """
        self.session = session or requests.Session()
        self.client_id: str = settings.SUUNTO_CLIENT_ID
        self.client_secret: str = settings.SUUNTO_CLIENT_SECRET
        self.subscription_key: str = settings.SUUNTO_SUBSCRIPTION_KEY
        self.api_base = settings.SUUNTO_API_BASE_URL.rstrip("/")
        self.auth_base = settings.SUUNTO_AUTH_BASE_URL.rstrip("/")

    # -- OAuth -------------------------------------------------------------

    def authorize_url(self, redirect_uri: str, state: str) -> str:
        """Return the URL that asks the reader to let Snowdesk in.

        Args:
            redirect_uri: Where Suunto sends the reader back (our callback).
            state: The per-session nonce the callback checks.

        Returns:
            The consent page's URL.

        """
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self.client_id,
                "redirect_uri": redirect_uri,
                "state": state,
            }
        )
        return f"{self.auth_base}/oauth/authorize?{query}"

    def exchange_code(self, code: str, redirect_uri: str) -> SuuntoTokens:
        """Swap the callback's authorisation code for tokens.

        Args:
            code: The ``code`` Suunto put on the callback.
            redirect_uri: The same redirect URI the consent URL named.

        Returns:
            The reader's tokens.

        """
        payload = self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
            }
        )
        return _tokens_from(payload)

    def refresh(self, refresh_token: str) -> SuuntoTokens:
        """Renew an access token.

        Args:
            refresh_token: The reader's refresh token.

        Returns:
            New tokens; the old refresh token is kept when Suunto issues no
            new one.

        Raises:
            SuuntoAuthExpired: Suunto refused the refresh token itself — a
                401, or the 400 an OAuth server gives an ``invalid_grant``.
                Only connecting again will help.

        """
        try:
            payload = self._token_request(
                {"grant_type": "refresh_token", "refresh_token": refresh_token}
            )
        except SuuntoError as exc:
            if exc.status_code == 400:
                raise SuuntoAuthExpired(str(exc), 400) from exc
            raise
        return _tokens_from(payload, refresh_fallback=refresh_token)

    def deauthorize(self, access_token: str) -> None:
        """Ask Suunto to revoke Snowdesk's access, best effort.

        A failure is logged and swallowed: the reader asked to disconnect,
        and deleting our copy of the tokens is what keeps that promise.

        Args:
            access_token: The reader's access token.

        """
        query = urlencode({"client_id": self.client_id})
        url = f"{self.auth_base}/oauth/deauthorize?{query}"
        try:
            response = self.session.get(
                url,
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=REQUEST_TIMEOUT,
            )
        except requests.RequestException as exc:
            logger.warning("suunto: deauthorize failed: %s", type(exc).__name__)
            return
        if not response.ok:
            self._log_refusal("deauthorize", response)

    # -- Routes ------------------------------------------------------------

    def import_route(self, access_token: str, gpx: str) -> dict[str, Any]:
        """Upload a GPX route to the reader's Suunto library.

        Args:
            access_token: The reader's access token.
            gpx: The GPX 1.1 document.

        Returns:
            Suunto's JSON answer, or an empty dict when it sent none.

        """
        url = f"{self.api_base}/v2/route/import"
        params: dict[str, str] = {}
        activities = settings.SUUNTO_ROUTE_ACTIVITY_IDS
        if activities:
            params["activities"] = ",".join(activities)
        response = self._send(
            "route import",
            "POST",
            url,
            params=params or None,
            data=gpx.encode("utf-8"),
            headers={
                "Content-Type": "application/gpx+xml",
                "Authorization": f"Bearer {access_token}",
                "Ocp-Apim-Subscription-Key": self.subscription_key,
            },
        )
        if not response.content:
            return {}
        try:
            answer = response.json()
        except ValueError:
            return {}
        return answer if isinstance(answer, dict) else {"result": answer}

    # -- Workouts (SNOW-1652) ----------------------------------------------

    def _api_headers(self, access_token: str) -> dict[str, str]:
        """Return the bearer and subscription-key headers every data call sends.

        Args:
            access_token: The reader's access token.

        Returns:
            The headers.

        """
        return {
            "Authorization": f"Bearer {access_token}",
            "Ocp-Apim-Subscription-Key": self.subscription_key,
        }

    def list_workouts(
        self,
        access_token: str,
        since: datetime,
        until: datetime,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Return one page of the reader's workouts that started in a window.

        Args:
            access_token: The reader's access token.
            since: The window's start, aware.
            until: The window's end, aware.
            limit: The page size.
            offset: How many workouts to skip.

        Returns:
            The page's workouts, each a dict with at least ``workoutKey``,
            ``activityId`` and ``startTime`` (epoch milliseconds).

        Raises:
            SuuntoAuthExpired: Suunto answered 401.
            SuuntoError: Any other failure, an answer that is not the
                envelope, or one whose ``error`` is set.

        """
        params = {
            "since": str(int(since.timestamp() * 1000)),
            "until": str(int(until.timestamp() * 1000)),
            "limit": str(limit),
            "offset": str(offset),
            # Filter by when the workout started, not when it last changed.
            "filter-by-modification-time": "false",
        }
        response = self._send(
            "workout list",
            "GET",
            f"{self.api_base}/v3/workouts",
            params=params,
            headers=self._api_headers(access_token),
        )
        try:
            envelope = response.json()
        except ValueError as exc:
            raise SuuntoError("Suunto's workout list was not JSON.") from exc
        if not isinstance(envelope, dict):
            raise SuuntoError("Suunto's workout list was not an object.")
        if envelope.get("error") is not None:
            raise SuuntoError(
                f"Suunto's workout list carried an error: {envelope['error']!r:.200}"
            )
        payload = envelope.get("payload") or []
        if not isinstance(payload, list):
            raise SuuntoError("Suunto's workout list payload was not a list.")
        return [item for item in payload if isinstance(item, dict)]

    def export_fit(self, access_token: str, workout_key: str) -> bytes:
        """Download one workout as a FIT file.

        Args:
            access_token: The reader's access token.
            workout_key: Suunto's key for the workout.

        Returns:
            The FIT file's bytes.

        Raises:
            SuuntoAuthExpired: Suunto answered 401.
            SuuntoError: Any other failure, or an empty answer.

        """
        url = f"{self.api_base}/v3/workouts/{quote(workout_key, safe='')}/fit"
        response = self._send(
            "workout export", "GET", url, headers=self._api_headers(access_token)
        )
        if not response.content:
            raise SuuntoError("Suunto's workout export was empty.")
        return response.content

    # -- Plumbing ----------------------------------------------------------

    def _token_request(self, form: dict[str, str]) -> dict[str, Any]:
        """POST a grant to the token endpoint and return its JSON.

        Args:
            form: The grant's form fields.

        Returns:
            The decoded answer.

        Raises:
            SuuntoError: The answer is not a JSON object.

        """
        response = self._send(
            "token",
            "POST",
            f"{self.auth_base}/oauth/token",
            data=form,
            auth=(self.client_id, self.client_secret),
        )
        try:
            payload = response.json()
        except ValueError as exc:
            raise SuuntoError("Suunto's token answer was not JSON.") from exc
        if not isinstance(payload, dict):
            raise SuuntoError("Suunto's token answer was not an object.")
        return payload

    def _send(
        self, what: str, method: str, url: str, **kwargs: Any
    ) -> requests.Response:
        """Send one request and map its failures onto our two exceptions.

        Args:
            what: A short label for the log.
            method: The HTTP method.
            url: The URL.
            **kwargs: Passed on to ``requests``.

        Returns:
            A 2xx response.

        Raises:
            SuuntoAuthExpired: Suunto answered 401.
            SuuntoError: Any other non-2xx answer, a timeout, or a
                connection failure.

        """
        try:
            response = self.session.request(
                method, url, timeout=REQUEST_TIMEOUT, **kwargs
            )
        except requests.Timeout as exc:
            logger.warning("suunto: %s timed out after %ss", what, REQUEST_TIMEOUT)
            raise SuuntoError(f"Suunto {what} timed out.") from exc
        except requests.RequestException as exc:
            logger.warning("suunto: %s failed: %s", what, type(exc).__name__)
            raise SuuntoError(f"Suunto {what} could not be reached.") from exc
        if response.status_code == 401:
            self._log_refusal(what, response)
            raise SuuntoAuthExpired(f"Suunto {what} answered 401.", 401)
        if not response.ok:
            self._log_refusal(what, response)
            raise SuuntoError(
                f"Suunto {what} answered {response.status_code}.",
                response.status_code,
            )
        return response

    @staticmethod
    def _log_refusal(what: str, response: requests.Response) -> None:
        """Log a non-2xx answer's status and the start of its body.

        Args:
            what: A short label for the log.
            response: The refused response.

        """
        logger.warning(
            "suunto: %s answered %s: %s",
            what,
            response.status_code,
            (response.text or "")[:_LOGGED_BODY_CHARS],
        )
