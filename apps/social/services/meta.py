"""
apps/social/services/meta.py — A thin client for Meta's Graph API (SNOW-1631).

Only the calls the social briefing makes, each one method, over ``requests``
against ``https://graph.facebook.com/<META_GRAPH_VERSION>/``:

- Instagram: a child container per image (``POST /<ig_user_id>/media`` with
  ``image_url`` and ``is_carousel_item``), the carousel container
  (``media_type=CAROUSEL``, ``children``, ``caption``), its ``status_code``,
  ``media_publish`` and the live post's ``permalink``; and, to recover a
  publish whose answer was lost, the account's recent media
  (``GET /<ig_user_id>/media``), since a ``PUBLISHED`` container does not
  name the media it became;
- Facebook: an unpublished Page photo per image (``POST /<page_id>/photos``
  with ``published=false``), the Page post that attaches them
  (``POST /<page_id>/feed`` with ``attached_media[i]``) and its
  ``permalink_url``;
- ``debug_token``, for ``check_social_token``.

Every failure — a network error, a non-2xx answer, an ``error`` object, an
answer without the id asked for — raises ``MetaError`` carrying Meta's own
message, so the caller records one string and never a traceback. The token
rides in an ``Authorization: Bearer`` header on every call — never in a query
string or form body, where proxies and access logs would keep it — and is
never logged.
"""

from __future__ import annotations

import datetime
import json
import logging
import time
from collections.abc import Callable, Sequence
from typing import Any

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

GRAPH_HOST = "https://graph.facebook.com"

# Seconds before one Graph call is abandoned.
REQUEST_TIMEOUT_S = 30

# How often, and how many times, a carousel container is asked whether it is
# ready to publish: about half a minute in all.
POLL_INTERVAL_S = 3.0
POLL_ATTEMPTS = 10

# How many times the account's media are read, after media_publish failed, for
# a carousel that went live all the same.
PUBLISH_CHECK_ATTEMPTS = 3

# A carousel container's status_code: ready to publish, or already published.
CONTAINER_FINISHED = "FINISHED"
CONTAINER_PUBLISHED = "PUBLISHED"

# How far back to look for a carousel whose publish answer was lost.
RECENT_MEDIA_FIELDS = "id,caption,media_type,timestamp"
RECENT_MEDIA_LIMIT = 10
# Meta's timestamps are to the second and its clock is not ours.
RECENT_MEDIA_SLACK = datetime.timedelta(minutes=1)

# The settings publishing needs, and the one checking the token needs.
PUBLISH_SETTINGS = ("META_PAGE_ID", "META_IG_USER_ID", "META_PAGE_TOKEN")
TOKEN_SETTINGS = ("META_PAGE_TOKEN",)


class MetaError(Exception):
    """A Graph API call failed; the message is what Meta (or the network) said."""


class MetaNotConfigured(Exception):
    """One or more Meta settings are empty."""

    def __init__(self, missing: Sequence[str]) -> None:
        """Name the empty settings in the message."""
        self.missing = list(missing)
        super().__init__(
            "Meta is not configured: set " + ", ".join(self.missing) + " (decouple)."
        )


def missing_settings(names: Sequence[str] = PUBLISH_SETTINGS) -> list[str]:
    """Return the settings in ``names`` that are empty.

    Args:
        names: Setting names to check.

    Returns:
        The empty ones, in the order given.

    """
    return [name for name in names if not str(getattr(settings, name, "")).strip()]


def require_settings(names: Sequence[str] = PUBLISH_SETTINGS) -> None:
    """Raise ``MetaNotConfigured`` when any of ``names`` is empty.

    Args:
        names: Setting names to check.

    Raises:
        MetaNotConfigured: Naming every empty setting.

    """
    missing = missing_settings(names)
    if missing:
        raise MetaNotConfigured(missing)


def _error_message(error: Any, status_code: int) -> str:
    """Return Meta's message with the numbers that say which error it was.

    One message covers several problems ("Application request limit reached"
    is code 4 whatever its subcode), so the code, subcode and trace id are
    kept with it.

    Args:
        error: The answer's ``error`` value, if any.
        status_code: The HTTP status.

    Returns:
        The message, e.g. ``"Limit reached (code 4, subcode 2207051)"``.

    """
    if not isinstance(error, dict):
        return f"HTTP {status_code}"
    message = str(error.get("message") or f"HTTP {status_code}")
    details = [
        f"{label} {error[key]}"
        for key, label in (
            ("code", "code"),
            ("error_subcode", "subcode"),
            ("fbtrace_id", "trace"),
        )
        if error.get(key)
    ]
    return f"{message} ({', '.join(details)})" if details else message


def _is_the_carousel(
    item: dict[str, Any], caption: str, since: datetime.datetime
) -> bool:
    """Say whether a recent-media item is the carousel posted with ``caption``.

    Args:
        item: One entry of ``GET /<ig_user_id>/media``'s ``data``.
        caption: The carousel's caption.
        since: The earliest it can have been posted.

    Returns:
        True for a carousel with that caption posted at or after ``since``.

    """
    if not item.get("id") or item.get("media_type") != "CAROUSEL_ALBUM":
        return False
    if str(item.get("caption") or "").strip() != caption.strip():
        return False
    try:
        posted = datetime.datetime.fromisoformat(str(item.get("timestamp")))
    except ValueError:
        return False
    return posted.tzinfo is not None and posted >= since - RECENT_MEDIA_SLACK


class MetaClient:
    """The Graph API calls the social briefing makes, with one token."""

    def __init__(
        self,
        token: str,
        version: str,
        *,
        session: Any = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Hold the token, the API version and the HTTP session.

        Args:
            token: The Page access token.
            version: The Graph API version, e.g. ``v26.0``.
            session: A ``requests.Session``-like object; a new one when None.
            sleep: How to wait between status polls (a test passes a no-op).

        """
        self._token = token
        self._base = f"{GRAPH_HOST}/{version.strip('/')}"
        self._session = session if session is not None else requests.Session()
        self._sleep = sleep

    @classmethod
    def from_settings(cls, names: Sequence[str] = PUBLISH_SETTINGS) -> MetaClient:
        """Build a client from the decouple settings, or raise if any is empty.

        Args:
            names: The settings the caller needs.

        Returns:
            A client on ``META_PAGE_TOKEN`` and ``META_GRAPH_VERSION``.

        Raises:
            MetaNotConfigured: A needed setting is empty.

        """
        require_settings(names)
        return cls(settings.META_PAGE_TOKEN, settings.META_GRAPH_VERSION or "v26.0")

    # -- transport ----------------------------------------------------------

    def _call(self, method: str, path: str, params: dict[str, Any]) -> dict[str, Any]:
        """Make one Graph call and return its JSON object.

        Args:
            method: ``GET`` or ``POST``.
            path: The path after the version, e.g. ``123/media``.
            params: Query (GET) or form (POST) parameters, without the token.

        Returns:
            The decoded JSON object.

        Raises:
            MetaError: The call failed in any way.

        """
        url = f"{self._base}/{path.lstrip('/')}"
        headers = {"Authorization": f"Bearer {self._token}"}
        try:
            if method == "GET":
                response = self._session.get(
                    url, params=params, headers=headers, timeout=REQUEST_TIMEOUT_S
                )
            else:
                response = self._session.post(
                    url, data=params, headers=headers, timeout=REQUEST_TIMEOUT_S
                )
        except requests.RequestException as exc:
            raise MetaError(f"{method} {path}: {exc.__class__.__name__}") from exc
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise MetaError(f"{method} {path}: HTTP {response.status_code}, not JSON")
        error = body.get("error")
        if error or not 200 <= response.status_code < 300:
            message = _error_message(error, response.status_code)
            raise MetaError(f"{method} {path}: {message}")
        return body

    def _id(self, body: dict[str, Any], what: str) -> str:
        """Return ``body["id"]`` as a string, or raise.

        Args:
            body: A Graph answer.
            what: What was being created, for the message.

        Returns:
            The id.

        Raises:
            MetaError: The answer carries no id.

        """
        value = body.get("id")
        if not value:
            raise MetaError(f"{what}: Meta answered without an id")
        return str(value)

    # -- Instagram ----------------------------------------------------------

    def create_image_container(self, ig_user_id: str, image_url: str) -> str:
        """Create one carousel item's container; return its id."""
        body = self._call(
            "POST",
            f"{ig_user_id}/media",
            {"image_url": image_url, "is_carousel_item": "true"},
        )
        return self._id(body, "Instagram image container")

    def create_carousel_container(
        self, ig_user_id: str, children: Sequence[str], caption: str
    ) -> str:
        """Create the carousel container over ``children``; return its id."""
        body = self._call(
            "POST",
            f"{ig_user_id}/media",
            {
                "media_type": "CAROUSEL",
                "children": ",".join(children),
                "caption": caption,
            },
        )
        return self._id(body, "Instagram carousel container")

    def wait_until_finished(self, container_id: str) -> str:
        """Poll a container's ``status_code`` until it can be published or was.

        Args:
            container_id: The carousel container.

        Returns:
            ``FINISHED`` (ready for ``media_publish``) or ``PUBLISHED`` (an
            earlier ``media_publish`` went through, though its answer may
            have been lost; publishing again would be refused).

        Raises:
            MetaError: It reports ``ERROR`` or ``EXPIRED``, or is still not
                finished after ``POLL_ATTEMPTS`` polls.

        """
        status = ""
        for attempt in range(POLL_ATTEMPTS):
            body = self._call("GET", container_id, {"fields": "status_code"})
            status = str(body.get("status_code", ""))
            if status in {CONTAINER_FINISHED, CONTAINER_PUBLISHED}:
                return status
            if status in {"ERROR", "EXPIRED"}:
                raise MetaError(f"Instagram container {container_id} is {status}")
            if attempt < POLL_ATTEMPTS - 1:
                self._sleep(POLL_INTERVAL_S)
        raise MetaError(
            f"Instagram container {container_id} not ready after "
            f"{POLL_ATTEMPTS} checks (last status {status or 'none'})"
        )

    def find_published_carousel(
        self, ig_user_id: str, caption: str, since: datetime.datetime
    ) -> str:
        """Return the id of the carousel already published with ``caption``.

        Meta's container object does not name the media a ``PUBLISHED``
        container became, so this reads the account's latest media and picks
        the carousel with the same caption posted at or after ``since``.

        Args:
            ig_user_id: The Instagram account.
            caption: The carousel's caption.
            since: The earliest it can have been posted.

        Returns:
            The live media's id.

        Raises:
            MetaError: The call failed, or no recent carousel matches.

        """
        body = self._call(
            "GET",
            f"{ig_user_id}/media",
            {"fields": RECENT_MEDIA_FIELDS, "limit": str(RECENT_MEDIA_LIMIT)},
        )
        for item in body.get("data") or []:
            if _is_the_carousel(item, caption, since):
                return str(item["id"])
        raise MetaError(
            "Instagram: the carousel was published but its media could not be "
            "found among the account's latest posts"
        )

    def find_after_failed_publish(
        self, ig_user_id: str, caption: str, since: datetime.datetime
    ) -> str | None:
        """Return the carousel's id if it went live although publishing failed.

        Meta can answer ``media_publish`` with an error, or not at all, and
        publish the post anyway: on 24 Dec 2026 "Application request limit
        reached" came back for a carousel that was live. The account's own
        media are the record, and are read a few times in case the post
        takes a moment to appear.

        Args:
            ig_user_id: The Instagram account.
            caption: The carousel's caption.
            since: The earliest it can have been posted.

        Returns:
            The live media's id, or None when it is not there or the media
            cannot be read.

        """
        for _ in range(PUBLISH_CHECK_ATTEMPTS):
            self._sleep(POLL_INTERVAL_S)
            try:
                return self.find_published_carousel(ig_user_id, caption, since)
            except MetaError as exc:
                logger.info("social: no live carousel after a failed publish: %s", exc)
        return None

    def publish_media(self, ig_user_id: str, creation_id: str) -> str:
        """Publish a finished container; return the live media's id."""
        body = self._call(
            "POST", f"{ig_user_id}/media_publish", {"creation_id": creation_id}
        )
        return self._id(body, "Instagram publish")

    def media_permalink(self, media_id: str) -> str:
        """Return a live Instagram post's permalink."""
        body = self._call("GET", media_id, {"fields": "permalink"})
        return str(body.get("permalink") or "")

    # -- Facebook -----------------------------------------------------------

    def upload_unpublished_photo(self, page_id: str, image_url: str) -> str:
        """Upload one photo to the Page without posting it; return its id."""
        body = self._call(
            "POST", f"{page_id}/photos", {"url": image_url, "published": "false"}
        )
        return self._id(body, "Facebook photo")

    def create_feed_post(
        self, page_id: str, message: str, photo_ids: Sequence[str]
    ) -> str:
        """Post ``message`` to the Page with the photos attached; return its id."""
        params: dict[str, Any] = {"message": message}
        for index, photo_id in enumerate(photo_ids):
            params[f"attached_media[{index}]"] = json.dumps({"media_fbid": photo_id})
        body = self._call("POST", f"{page_id}/feed", params)
        return self._id(body, "Facebook post")

    def post_permalink(self, post_id: str) -> str:
        """Return a live Page post's permalink."""
        body = self._call("GET", post_id, {"fields": "permalink_url"})
        return str(body.get("permalink_url") or "")

    # -- token --------------------------------------------------------------

    def debug_token(self) -> dict[str, Any]:
        """Return ``debug_token``'s ``data`` for this client's own token.

        The token inspected goes as ``input_token``, as Meta requires; the
        call itself is authorised by the same token in the header.

        Returns:
            Meta's ``data`` object: ``is_valid``, ``expires_at`` and the rest.

        Raises:
            MetaError: The call failed.

        """
        body = self._call("GET", "debug_token", {"input_token": self._token})
        data = body.get("data")
        if not isinstance(data, dict):
            raise MetaError("debug_token: Meta answered without data")
        return data
