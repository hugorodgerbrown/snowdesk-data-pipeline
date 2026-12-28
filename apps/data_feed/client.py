"""
apps/data_feed/client.py — Reading the production data feed over HTTPS.

``FeedClient`` is the client side of ``/api/data/v1/``: it gets an access
token with the OAuth 2 client-credentials grant — or is handed one minted
ahead of time with ``mint_feed_token`` (SNOW-1254) — then walks a feed page
by page, following ``next_cursor`` until the server says there is no more.

Four rules:

* **HTTPS only.** The feed carries a bearer token and the token request
  carries the client secret, so a plain-HTTP URL is refused — except for a
  loopback host, which is how the feed is exercised against a local
  ``runserver``.
* **The token is bound to the feed URL** (RFC 8707 ``resource``). The server
  refuses an unbound token, and a bound one opens nothing outside
  ``/api/data/v1/``.
* **One token per run, renewed once on a 401.** Tokens last an hour; a long
  backfill can outlive one, so a 401 mid-walk fetches a fresh token and
  retries that page once. A second 401 is a real refusal and raises. A
  minted token cannot be renewed, so its first 401 raises at once and says
  so: it has expired or been revoked.
* **Paced under production's rate limit.** The feed answers at most 240
  requests a minute from one address; a walk of the storm grid's forecasts
  is hundreds of pages, so requests are spaced at least
  ``MIN_REQUEST_INTERVAL`` apart. A 429 is waited out (its ``Retry-After``,
  capped) and the page asked for again, up to ``RATE_LIMIT_RETRIES`` times.

Plain ``requests`` with a module-level timeout, as every other outbound
call in the project.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from time import monotonic, sleep
from typing import Any
from urllib.parse import urlsplit

import requests

from apps.data_feed import contract

logger = logging.getLogger(__name__)

# Seconds. A page is at most MAX_LIMIT rows from one indexed query.
REQUEST_TIMEOUT = 60

# Seconds between the starts of two requests: at most 200 a minute, under
# the 240 a minute production's feed view allows one address.
MIN_REQUEST_INTERVAL = 0.3

# How often a 429 is waited out before the page counts as refused.
RATE_LIMIT_RETRIES = 3

# Seconds to wait on a 429 with no usable Retry-After, and the most a
# Retry-After is believed: production's limit is per minute.
RATE_LIMIT_DEFAULT_WAIT = 60
RATE_LIMIT_MAX_WAIT = 120

# Hosts a plain-HTTP feed URL is allowed for: a local runserver.
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1"})


class FeedError(Exception):
    """The feed could not be read: refused, unreachable, or malformed."""


class FeedNotServed(FeedError):
    """The service answered 404: it does not serve this feed (SNOW-1727).

    Staging often runs a release ahead of production, so it can ask for a
    feed production's release does not have yet. A caller may skip such a
    feed with a warning rather than fail.
    """


def _refusal(url: str, response: requests.Response) -> FeedError:
    """Return the error for a page's non-200 answer.

    A 404 is ``FeedNotServed`` (SNOW-1727); any other status a ``FeedError``.

    Args:
        url: The page's URL.
        response: The non-200 answer.

    Returns:
        The error to raise, naming the status and the body's start.

    """
    message = f"GET {url} answered {response.status_code}: {response.text[:200]}"
    if response.status_code == 404:
        return FeedNotServed(message)
    return FeedError(message)


@dataclass(frozen=True)
class FeedPage:
    """One page of a feed.

    Attributes:
        results: The page's items.
        count: How many items the whole walk returns — sent on the first
            page only, None on the rest.

    """

    results: list[dict[str, Any]]
    count: int | None


def _retry_after(response: requests.Response) -> float:
    """Return the seconds a 429 asks the client to wait, within bounds.

    Args:
        response: A 429 response.

    Returns:
        Its ``Retry-After`` in seconds, at most ``RATE_LIMIT_MAX_WAIT``;
        ``RATE_LIMIT_DEFAULT_WAIT`` when it is missing or not a number of
        seconds.

    """
    try:
        seconds = int(response.headers.get("Retry-After", ""))
    except ValueError:
        return RATE_LIMIT_DEFAULT_WAIT
    return min(max(seconds, 0), RATE_LIMIT_MAX_WAIT)


def _json(response: requests.Response) -> Any:
    """Return ``response``'s decoded JSON body, or raise ``FeedError``.

    Args:
        response: A response whose status has already been checked.

    Returns:
        The decoded body, of whatever JSON type it is.

    Raises:
        FeedError: The body is not JSON, so the caller's FeedError handling
            (and the run's failed status) applies rather than a traceback.

    """
    try:
        return response.json()
    except ValueError as exc:
        raise FeedError(f"{response.url} did not answer with JSON") from exc


def v2_url(url: str) -> str:
    """Return the ``/api/data/v2/`` base beside a configured feed URL.

    ``DATA_FEED_URL`` names v1, which ``pull_production_data`` reads;
    ``pull_reference_data`` reads v2 on the same host (SNOW-1272).

    Args:
        url: The configured ``DATA_FEED_URL``.

    Returns:
        The same URL with its trailing ``/v1/`` as ``/v2/``; unchanged when
        it already names v2.

    Raises:
        FeedError: It names neither version.

    """
    base = url.rstrip("/") + "/"
    if base.endswith("/v2/"):
        return base
    if base.endswith("/v1/"):
        return base[: -len("v1/")] + "v2/"
    raise FeedError(f"DATA_FEED_URL {url!r} does not end in /v1/ or /v2/")


def check_feed_url(url: str) -> str:
    """Return ``url`` normalised to end in a slash, or raise if it is unusable.

    Args:
        url: The configured ``DATA_FEED_URL``.

    Returns:
        The URL with exactly one trailing slash.

    Raises:
        FeedError: It is empty, not absolute, or plain HTTP to a remote host.

    """
    parts = urlsplit(url)
    if not parts.scheme or not parts.hostname:
        raise FeedError(f"DATA_FEED_URL {url!r} is not an absolute URL")
    if parts.scheme != "https" and not (
        parts.scheme == "http" and parts.hostname in LOOPBACK_HOSTS
    ):
        raise FeedError(
            f"DATA_FEED_URL {url!r} is not HTTPS. The feed carries a bearer "
            "token and the token request carries the client secret; plain "
            "HTTP is allowed only for a loopback host."
        )
    return url.rstrip("/") + "/"


class FeedClient:
    """A client-credentials session against one data feed.

    Args:
        base_url: The feed's base URL, e.g. ``https://snowdesk.info/api/data/v1/``.
        client_id: The service client's id.
        client_secret: The service client's secret.
        session: An optional ``requests.Session`` (tests pass a stub).

    """

    def __init__(
        self,
        base_url: str,
        client_id: str = "",
        client_secret: str = "",
        session: requests.Session | None = None,
        *,
        token: str = "",
    ) -> None:
        """Validate the URL and hold the credentials; no request is made yet.

        Args:
            base_url: The feed's base URL.
            client_id: A service client's id, for the client-credentials grant.
            client_secret: That client's secret.
            session: The ``requests`` session to use (tests pass a stub).
            token: A bearer token minted with ``mint_feed_token``. When set it
                is used as it is and the client credentials are not needed.

        Raises:
            FeedError: The URL is refused, or neither a token nor a client
                id and secret were given.

        """
        self.base_url = check_feed_url(base_url)
        if not token and not (client_id and client_secret):
            raise FeedError("a feed token or a client id and secret is required")
        parts = urlsplit(self.base_url)
        self.token_url = f"{parts.scheme}://{parts.netloc}/oauth/token/"
        self._client_id = client_id
        self._client_secret = client_secret
        self._session = session or requests.Session()
        self._minted = bool(token)
        self._token: str | None = token or None
        self._last_request: float | None = None

    def _fetch_token(self) -> str:
        """Exchange the client credentials for a token bound to the feed.

        Returns:
            The access token.

        Raises:
            FeedError: The server refused the credentials or answered badly.

        """
        try:
            response = self._session.post(
                self.token_url,
                data={
                    "grant_type": "client_credentials",
                    "scope": contract.SCOPE,
                    "resource": self.base_url,
                },
                auth=(self._client_id, self._client_secret),
                timeout=REQUEST_TIMEOUT,
            )
        except requests.RequestException as exc:
            raise FeedError(f"token request to {self.token_url} failed: {exc}") from exc
        if response.status_code != 200:
            raise FeedError(
                f"token request refused ({response.status_code}): {response.text[:200]}"
            )
        body = _json(response)
        token = body.get("access_token") if isinstance(body, dict) else None
        if not isinstance(token, str) or not token:
            raise FeedError("token response carried no access_token")
        logger.debug("data feed: token issued by %s", self.token_url)
        return token

    def _pace(self) -> None:
        """Wait until ``MIN_REQUEST_INTERVAL`` has passed since the last request."""
        if self._last_request is not None:
            wait = MIN_REQUEST_INTERVAL - (monotonic() - self._last_request)
            if wait > 0:
                sleep(wait)
        self._last_request = monotonic()

    def _send(self, url: str, params: dict[str, str]) -> requests.Response:
        """GET one page, paced, waiting out each 429 up to ``RATE_LIMIT_RETRIES``.

        Args:
            url: The feed URL.
            params: Query parameters.

        Returns:
            The first answer that is not a 429, or the last 429.

        Raises:
            FeedError: The request could not be made.

        """
        retries = 0
        while True:
            self._pace()
            try:
                response = self._session.get(
                    url,
                    params=params,
                    headers={"Authorization": f"Bearer {self._token}"},
                    timeout=REQUEST_TIMEOUT,
                )
            except requests.RequestException as exc:
                raise FeedError(f"GET {url} failed: {exc}") from exc
            if response.status_code != 429 or retries == RATE_LIMIT_RETRIES:
                return response
            retries += 1
            wait = _retry_after(response)
            logger.warning(
                "data feed: %s is rate limited; waiting %ss (retry %d of %d)",
                url,
                wait,
                retries,
                RATE_LIMIT_RETRIES,
            )
            sleep(wait)

    def _get(self, url: str, params: dict[str, str]) -> dict[str, Any]:
        """GET one page, renewing the token once if it has expired.

        Rate limiting is ``_send``'s: a 429 that outlasts its retries is
        refused here like any other non-200.

        Args:
            url: The feed URL.
            params: Query parameters.

        Returns:
            The decoded JSON body.

        Raises:
            FeedNotServed: The service answered 404 (SNOW-1727).
            FeedError: Refused twice, a non-200 answer, or a body that is not
                a JSON object.

        """
        for attempt in (1, 2):
            if self._token is None:
                self._token = self._fetch_token()
            response = self._send(url, params)
            if response.status_code == 401 and self._minted:
                raise FeedError(
                    f"GET {url} refused the feed token: it has expired or been "
                    "revoked. Mint a new one on production with mint_feed_token."
                )
            if response.status_code == 401 and attempt == 1:
                self._token = None
                continue
            if response.status_code != 200:
                raise _refusal(url, response)
            body = _json(response)
            if not isinstance(body, dict) or not isinstance(body.get("results"), list):
                raise FeedError(f"GET {url} did not answer with a feed page")
            return body
        raise FeedError(f"GET {url} refused the token twice")  # pragma: no cover

    def count(
        self,
        feed: str,
        *,
        day_from: str | None = None,
        day_to: str | None = None,
    ) -> int:
        """Return how many rows ``feed`` serves, from one one-row page (SNOW-1706).

        The first page of any walk carries ``count``; asking for one row
        reads it without walking the feed.

        Args:
            feed: The feed's name.
            day_from: Only rows whose day is on or after this ISO date.
            day_to: Only rows whose day is on or before this ISO date.

        Returns:
            The rows the whole walk would return.

        Raises:
            FeedError: The page could not be read, or carried no count.

        """
        params: dict[str, str] = {"limit": "1"}
        if day_from:
            params["from"] = day_from
        if day_to:
            params["to"] = day_to
        url = f"{self.base_url}{feed}/"
        count = self._get(url, params).get("count")
        if not isinstance(count, int):
            raise FeedError(f"GET {url} carried no count")
        return count

    def pages(
        self,
        feed: str,
        *,
        since: str | None = None,
        day_from: str | None = None,
        day_to: str | None = None,
    ) -> Iterator[FeedPage]:
        """Walk ``feed`` from the start (or ``since``), one page at a time.

        Args:
            feed: The feed's name, one of ``contract.FEEDS`` (or a v2 feed).
            since: Only rows updated at or after this ISO 8601 datetime.
            day_from: Only rows whose day is on or after this ISO date.
            day_to: Only rows whose day is on or before this ISO date.

        Yields:
            Each page, in order, until ``next_cursor`` is null.

        """
        url = f"{self.base_url}{feed}/"
        params: dict[str, str] = {"limit": str(contract.MAX_LIMIT)}
        if since:
            params["since"] = since
        if day_from:
            params["from"] = day_from
        if day_to:
            params["to"] = day_to
        while True:
            body = self._get(url, params)
            yield FeedPage(results=body["results"], count=body.get("count"))
            cursor = body.get("next_cursor")
            if not cursor:
                return
            params = {**params, "cursor": cursor}
