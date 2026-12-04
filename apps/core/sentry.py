"""
apps/core/sentry.py — Sentry error tracking (SNOW-1181).

Two entry points:

* ``init_sentry(dsn, environment, release)`` — called once from
  ``config/settings/base.py``. A no-op for an empty DSN, so dev and test
  never initialise the SDK. The default Django and logging integrations
  then report every unhandled view exception and every ``logger.error`` /
  ``logger.exception`` — management commands and task workers included,
  which is how a failed bulletin fetch reaches Sentry.
* ``capture_js_error(properties, ...)`` — called by the ``/api/telemetry``
  receiver for each ``js.error`` envelope. The browser never talks to
  Sentry itself: ``static/js/error_reporting.js`` keeps reporting to our
  own endpoint, so there is no third-party script, no CSP change, and
  SNOW-894's redaction still runs before anything leaves the device.
* ``capture_download_failure(properties, ...)`` — called by the same
  receiver for each ``pwa.download.failed`` envelope (SNOW-1582): one
  issue per stage, reason and failure kind, with the failed paths (never a
  query string) as extras.

Privacy, by configuration rather than by convention (Sentry SDK 3's
``data_collection``, whose defaults collect more than SDK 2's did):

* ``user_info: False`` — no user, IP address or email. It also means the
  integration never reads ``request.user``, so it never touches the
  session and never adds ``Vary: Cookie`` to a CDN-cacheable response.
* ``cookies`` and ``url_query_params`` off — no cookie or query parameter,
  sensitive name or not.
* ``stack_frame_variables: False`` — no frame locals, which can hold
  anything in scope at the crash.
* ``http_bodies: []`` — no POST bodies, nor any outgoing request or
  response body.
* ``database_query_data: False`` — no SQL parameters in query
  breadcrumbs, where a login's lookup would carry an email address.
* ``_before_send`` drops the request URL, query string and ``Referer``.
  Account-access and share URLs carry tokens, and a token is a capability;
  the event's transaction is the route pattern, which says where it
  happened without them. A browser report's ``pathname`` is reduced to its
  route pattern the same way (``_route_of``).
* Log records become events at ERROR and above, but never breadcrumbs
  (``breadcrumb_level=None``; SDK 3 records INFO breadcrumbs by default)
  nor Sentry logs (``level=None``): some INFO lines name a share token,
  and a breadcrumb would carry it into the next error's event.
* SDK 3 names a request's transaction by its route pattern, which is what
  ``_before_send`` relies on once it has dropped the URL.

Any Sentry-compatible host (GlitchTip, Better Stack) works by changing
``SENTRY_DSN`` alone.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

import sentry_sdk
from django.urls import Resolver404, resolve
from sentry_sdk.integrations.django import DjangoIntegration
from sentry_sdk.integrations.logging import LoggingIntegration

if TYPE_CHECKING:
    from sentry_sdk.types import Event, Hint

logger = logging.getLogger(__name__)


def _before_send(event: Event, hint: Hint) -> Event:
    """Strip the request URL, query string and Referer from an outgoing event.

    Args:
        event: The Sentry event about to be sent.
        hint: Sentry's hint dict (unused).

    Returns:
        The event, without ``request.url``, ``request.query_string`` or a
        ``Referer`` header.

    """
    request = event.get("request")
    if isinstance(request, dict):
        request.pop("url", None)
        request.pop("query_string", None)
        headers = request.get("headers")
        if isinstance(headers, dict):
            for name in [key for key in headers if key.lower() == "referer"]:
                del headers[name]
    return event


def init_sentry(dsn: str, environment: str, release: str) -> bool:
    """Initialise the Sentry SDK, or do nothing when ``dsn`` is empty.

    Args:
        dsn: The project DSN; empty or blank leaves the SDK uninitialised.
        environment: The environment label (``SITE_ENVIRONMENT``).
        release: The release identifier (``RELEASE_VERSION``).

    Returns:
        True when the SDK was initialised.

    """
    dsn = (dsn or "").strip()
    if not dsn:
        return False
    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        release=release,
        integrations=[
            DjangoIntegration(),
            LoggingIntegration(
                level=None, event_level=logging.ERROR, breadcrumb_level=None
            ),
        ],
        data_collection={
            "user_info": False,
            "cookies": {"mode": "off"},
            "url_query_params": {"mode": "off"},
            "http_bodies": [],
            "stack_frame_variables": False,
            "database_query_data": False,
        },
        traces_sample_rate=0.0,
        before_send=_before_send,
    )
    return True


def _route_of(pathname: str) -> str:
    """Return the route pattern ``pathname`` resolves to, or ``"?"``.

    ``/account/access/abc123/`` becomes ``/account/access/<str:token>/``,
    so the token never leaves the server. A path that does not resolve is
    replaced outright: it could carry anything.

    Args:
        pathname: The browser's ``location.pathname``.

    Returns:
        The route pattern with a leading slash, or ``"?"``.

    """
    if not pathname:
        return ""
    try:
        match = resolve(pathname)
    except Resolver404:
        return "?"
    return "/" + match.route.lstrip("/")


# Browser errors that are not ours. Microsoft's link scanners (Outlook Safe
# Links, Defender) open emailed links in a headless browser that rejects a
# promise with this message on whatever page it lands on — in practice the
# account-access link. Nothing in static/js calls a method named "update" by
# id, so a match is never a Snowdesk bug.
_FOREIGN_JS_ERRORS = (
    re.compile(r"^Object Not Found Matching Id:\d+, MethodName:\w+, ParamCount:\d+$"),
)


def _is_foreign_js_error(message: str) -> bool:
    """Return True when ``message`` is a known error from someone else's script.

    Args:
        message: The browser report's error message.

    Returns:
        True when the message matches an entry in ``_FOREIGN_JS_ERRORS``.

    """
    return any(pattern.match(message) for pattern in _FOREIGN_JS_ERRORS)


def capture_js_error(
    properties: dict[str, object],
    *,
    client_version: str,
    platform: str | None,
) -> None:
    """Report one browser ``js.error`` envelope to Sentry.

    An opted-in report carries ``message``, ``filename``, ``lineno``,
    ``colno`` and ``stack``; an opted-out one only ``kind`` and
    ``pathname`` (SNOW-894). Issues group on message + filename when there
    is a message, and on pathname + kind otherwise, so an opted-out crash
    still counts against the page it happened on. The page is its route
    pattern, never the path, and the path is replaced by the pattern
    wherever else it appears — an inline script's ``filename`` and stack
    frames are the document's own URL. A report whose message matches
    ``_FOREIGN_JS_ERRORS`` is dropped. A no-op when the SDK is not
    initialised.

    Args:
        properties: The envelope's ``properties``, already redacted
            client-side.
        client_version: The envelope's client build.
        platform: The envelope's platform, when present.

    """
    raw_path = str(properties.get("pathname") or "")
    pathname = _route_of(raw_path)

    def scrub(value: object) -> object:
        if isinstance(value, str) and raw_path and raw_path != "/":
            return value.replace(raw_path, pathname)
        return value

    message = str(scrub(properties.get("message") or ""))
    if _is_foreign_js_error(message):
        logger.debug("sentry: dropped a foreign browser error on %s", pathname)
        return
    filename = str(scrub(properties.get("filename") or ""))
    kind = str(properties.get("kind") or "")
    if message:
        fingerprint = ["js.error", message, filename]
    else:
        fingerprint = ["js.error", pathname, kind]
    event: Event = {
        "level": "error",
        "logger": "js.error",
        "message": message or f"JavaScript {kind or 'error'} on {pathname or '?'}",
        "fingerprint": fingerprint,
        "tags": {
            "source": "browser",
            "kind": kind,
            "pathname": pathname,
            "client_version": client_version,
            "platform": platform or "",
        },
        "extra": {
            key: scrub(properties[key])
            for key in ("filename", "lineno", "colno", "stack")
            if key in properties
        },
    }
    sentry_sdk.capture_event(event)


# Bounds on what a ``pwa.download.failed`` event can put into Sentry
# (SNOW-1582), matching apps/analytics/schema.py's.
_DOWNLOAD_TAG_MAX = 40
_DOWNLOAD_PATH_MAX = 300
_DOWNLOAD_FAILURES_MAX = 5


def _clamp(value: object, limit: int) -> str:
    """Return ``value`` as a string of at most ``limit`` characters."""
    return str(value or "")[:limit]


def is_device_side(properties: dict[str, object]) -> bool:
    """Return whether a failed download says only that the device went quiet.

    Two shapes, neither a fault Snowdesk can fix, both seen from one
    Android phone in December 2026:

    * a background Sync whose every failure is ``connection`` with no HTTP
      status, the server having answered none of them (``answered`` is 0):
      the phone lost its network part-way through;
    * a ``stopped`` run that had planned nothing: the page closed before
      the download began.

    These are still logged at WARNING by the receiver; they just make no
    Sentry issue. A Download or Retry the reader started is always sent,
    and so is a stopped run that had work planned.

    Args:
        properties: The envelope's ``properties``.

    Returns:
        True when the event should not be sent.

    """
    if properties.get("outcome") == "stopped":
        return not any(properties.get(key) for key in ("planned", "ok", "failed"))
    if properties.get("run_kind") != "sync" or properties.get("kind") != "connection":
        return False
    failures = properties.get("failures")
    if not isinstance(failures, list):
        return False
    # ``failures`` is the first five only, so the client counts the ones
    # the server answered across all of them. A client from before
    # ``answered`` is judged on the list alone, and only when the list is
    # the whole set.
    if "answered" in properties:
        if properties["answered"] != 0:
            return False
    elif properties.get("failed") != len(failures):
        return False
    return all(
        isinstance(failure, dict)
        and failure.get("kind") == "connection"
        and failure.get("status") is None
        for failure in failures
    )


def capture_download_failure(
    properties: dict[str, object],
    *,
    client_version: str,
    platform: str | None,
) -> None:
    """Report one failed map download to Sentry (SNOW-1582).

    The envelope comes from static/js/download_run_log.js when a run ends
    failed or is found stopped. Issues group on the stage that failed, the
    reason it gave and the kind of its first failure, so "warm, not found"
    and "content-plan, connection" are separate issues however many areas
    hit them. A run that only says the device lost its network, or closed
    before it began, is not sent (``is_device_side``). The counts and up
    to five failed paths go in extras; the schema has already refused a
    path with a query string, and the path is cut at ``?`` again here in
    case a caller skips it. A no-op when the SDK is not initialised.

    Args:
        properties: The envelope's ``properties``.
        client_version: The envelope's client build.
        platform: The envelope's platform, when present.

    """
    if is_device_side(properties):
        logger.debug("Download failure not sent: the device went quiet")
        return
    # The receiver's schema has already held each of these to its
    # vocabulary; clamped again here, because they make the fingerprint and
    # a caller that skipped the schema must not mint issues at will.
    stage = _clamp(properties.get("stage"), _DOWNLOAD_TAG_MAX)
    reason = _clamp(properties.get("reason"), _DOWNLOAD_TAG_MAX)
    kind = _clamp(properties.get("kind"), _DOWNLOAD_TAG_MAX)
    run_kind = _clamp(properties.get("run_kind"), _DOWNLOAD_TAG_MAX)
    raw_failures = properties.get("failures")
    failures = [
        {
            "path": _clamp(
                re.split(r"[?#]", str(failure.get("path") or ""), maxsplit=1)[0],
                _DOWNLOAD_PATH_MAX,
            ),
            "status": failure.get("status"),
            "kind": _clamp(failure.get("kind"), _DOWNLOAD_TAG_MAX),
        }
        for failure in (raw_failures if isinstance(raw_failures, list) else [])[
            :_DOWNLOAD_FAILURES_MAX
        ]
        if isinstance(failure, dict)
    ]
    event: Event = {
        "level": "warning",
        "logger": "pwa.download.failed",
        "message": f"Map download failed at {stage or '?'}: {reason or '?'}"
        + (f" ({kind})" if kind else ""),
        "fingerprint": ["pwa.download.failed", stage, reason, kind],
        "tags": {
            "source": "browser",
            "run_kind": run_kind,
            "stage": stage,
            "reason": reason,
            "failure_kind": kind,
            "outcome": _clamp(properties.get("outcome"), _DOWNLOAD_TAG_MAX),
            "client_version": client_version,
            "platform": platform or "",
        },
        "extra": {
            **{
                key: properties[key]
                for key in ("planned", "ok", "failed")
                if key in properties
            },
            "failures": failures,
        },
    }
    sentry_sdk.capture_event(event)
