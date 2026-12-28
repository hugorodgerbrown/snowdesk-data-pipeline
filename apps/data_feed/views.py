"""
apps/data_feed/views.py — The data feed endpoints, ``GET /api/data/v1/<feed>/``.

One view serves all four v1 feeds (``bulletins``, ``weather``,
``locations``, ``resorts``) and the six under ``/api/data/v2/``
(``weather``, SNOW-1253; ``locations``, ``passes``, ``resorts``,
SNOW-1271; ``day-ratings``, SNOW-1270; ``bulletins``, SNOW-1272);
``feeds.py`` says what each reads and ``auth.py`` who may read it. Query
parameters, all optional:

* ``since`` — ISO 8601 datetime with an offset; only rows updated at or
  after it.
* ``cursor`` — the previous page's ``next_cursor``.
* ``limit`` — page size, default 100, at most 500.
* ``from`` / ``to`` — ISO 8601 dates, inclusive; only rows whose day (a
  bulletin's target day, a weather or rating day) falls in the window. A
  feed with no day answers 400 (SNOW-1272).

A bad parameter is a 400 with a JSON ``error``: a fixed message per
parameter, never the exception's text. Every response is
``no-store``: it is a per-client read of live data, not a page to cache.

One address may make ``FEED_RATE`` requests; past it the answer is a 429
with ``Retry-After``, before the token is looked at, so a client can tell
"slow down" from "refused" and wait (``FeedClient`` does). Django-ratelimit's
own block would raise ``PermissionDenied``, a 403 indistinguishable from a
refused token, which is how a too-fast staging pull failed on 28 Dec 2026.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from functools import wraps
from typing import Any

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.http import require_GET
from django_ratelimit.decorators import ratelimit

from apps.data_feed.auth import require_feed_token
from apps.data_feed.feeds import FEEDS, FEEDS_V2
from apps.ingest.public import (
    FEED_PARAMETER_ERRORS,
    FeedQueryError,
    feed_page,
    parse_feed_day,
    parse_feed_limit,
    parse_feed_since,
)

logger = logging.getLogger(__name__)

# Requests one address may make; the limit is a fixed window, so a limited
# client waits at most the window.
FEED_RATE = "240/m"
RETRY_AFTER_SECONDS = 60


def answer_429_when_limited(
    view: Callable[..., HttpResponse],
) -> Callable[..., HttpResponse]:
    """Answer a 429 with ``Retry-After`` once ``@ratelimit`` has marked the request.

    Args:
        view: The view to guard; it runs only for a request within the rate.

    Returns:
        The guarded view.

    """

    @wraps(view)
    def wrapped(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if getattr(request, "limited", False):
            logger.warning("data feed: rate limited a request for %s", request.path)
            response = JsonResponse(
                {"error": "rate_limited", "status": 429}, status=429
            )
            response["Retry-After"] = str(RETRY_AFTER_SECONDS)
            response["Cache-Control"] = "no-store"
            return response
        return view(request, *args, **kwargs)

    return wrapped


@ratelimit(key="ip", rate=FEED_RATE, block=False)
@answer_429_when_limited
@require_GET
@require_feed_token
def feed(request: HttpRequest, name: str, version: int = 1) -> HttpResponse:
    """Return one page of the feed called ``name``.

    Args:
        request: The authenticated GET.
        name: The feed, one of ``feeds.FEEDS`` — or of ``feeds.FEEDS_V2``
            when ``version`` is 2 (the URLconf allows no other).
        version: The URL's version, 1 or 2.

    Returns:
        The page as JSON, or a 400 naming the bad parameter.

    """
    try:
        body = feed_page(
            (FEEDS_V2 if version == 2 else FEEDS)[name],
            since=parse_feed_since(request.GET.get("since")),
            cursor=request.GET.get("cursor") or None,
            limit=parse_feed_limit(request.GET.get("limit")),
            day_from=parse_feed_day(request.GET.get("from"), "from"),
            day_to=parse_feed_day(request.GET.get("to"), "to"),
        )
    except FeedQueryError as exc:
        logger.info("data feed: bad %s parameter: %s", exc.param, exc)
        response: HttpResponse = JsonResponse(
            {"error": FEED_PARAMETER_ERRORS.get(exc.param, "invalid parameter")},
            status=400,
        )
    else:
        logger.info(
            "data feed: client=%s feed=%s items=%d",
            request.feed_client.client_id,  # type: ignore[attr-defined]
            name,
            len(body["results"]),
        )
        response = JsonResponse(body)
    response["Cache-Control"] = "no-store"
    return response
