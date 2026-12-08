"""
apps/social/api.py — The render job's three endpoints (SNOW-1631).

GitHub Actions' ``bin/render-social-briefing`` photographs the day's slides
and reports back here. Every endpoint is JSON, CSRF-exempt, and admits only
``Authorization: Bearer <SOCIAL_RENDER_TOKEN>``, compared in constant time; an
empty ``SOCIAL_RENDER_TOKEN`` refuses every call.

- ``GET /api/social/briefing/<YYYY-MM-DD>/`` — the day's row, or, with no
  row, the resort the rotation would pick (``"preview": true``). Writes
  nothing, ever.
- ``POST /api/social/briefing/<id>/ready/`` — ``{"image_urls": [4 URLs]}``
  moves the row ``PENDING → READY``. Every URL must sit under
  ``SOCIAL_IMAGE_BASE_URL``; with that setting empty the call is refused
  with a 409, as Meta could be pointed at any host.
- ``POST /api/social/briefing/<id>/failed/`` — ``{"stage": "render",
  "message": "…"}`` records the error at ``RENDER`` and mails admins once;
  the row stays ``PENDING`` so the next render run retries it.

A malformed body is a 400; a row past the state a call needs is a 409 with
the row as it is; repeating a call is a no-op that answers 200.
"""

from __future__ import annotations

import datetime
import json
import logging
from collections.abc import Callable
from functools import wraps
from typing import Any
from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.urls import reverse
from django.utils.crypto import constant_time_compare
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from apps.public.social_briefing import SLIDE_COUNT
from apps.social import rotation
from apps.social.models import SocialPost
from apps.social.services import briefing_post
from apps.social.services.briefing_post import TransitionRefused

logger = logging.getLogger(__name__)

# The longest failure message kept on a row.
MAX_MESSAGE_LENGTH = 2000


def require_render_token(
    view: Callable[..., HttpResponse],
) -> Callable[..., HttpResponse]:
    """Admit only the render job's bearer token.

    CSRF-exempt: it reads only the Authorization header, which a cross-site
    form cannot set, and ignores cookies.

    Args:
        view: The endpoint.

    Returns:
        The guarded endpoint; a 401 without the right token.

    """

    @wraps(view)
    def wrapped(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        expected = settings.SOCIAL_RENDER_TOKEN
        header = request.headers.get("Authorization", "")
        scheme, _, presented = header.partition(" ")
        if (
            not expected
            or scheme.lower() != "bearer"
            or not constant_time_compare(presented.strip(), expected)
        ):
            logger.warning("social api: refused %s %s", request.method, request.path)
            return JsonResponse({"error": "unauthorised"}, status=401)
        return view(request, *args, **kwargs)

    return csrf_exempt(wrapped)  # nosemgrep: bearer header only, see docstring


def _slide_paths(slug: str, day: datetime.date) -> list[str]:
    """Return the five slide pages' paths for ``slug`` on ``day``."""
    return [
        reverse("public:briefing_slide", args=[slug, day.isoformat(), n])
        for n in range(1, SLIDE_COUNT + 1)
    ]


def serialise(post: SocialPost) -> dict[str, Any]:
    """Return the row as the render job reads it.

    Args:
        post: The row, with its resort loaded.

    Returns:
        A JSON-ready dict.

    """
    slug = post.resort.slug if post.resort else None
    return {
        "id": post.pk,
        "day": post.day.isoformat(),
        "status": post.status,
        "held": post.held,
        "resort": slug,
        "slides": _slide_paths(slug, post.day) if slug else [],
        "image_urls": list(post.image_urls),
        "caption": post.caption,
        "preview": False,
    }


def _body(request: HttpRequest) -> dict[str, Any] | None:
    """Return the request's JSON object, or None when it is not one."""
    try:
        body = json.loads(request.body or b"")
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _bad(message: str) -> JsonResponse:
    """Return a 400 naming what is wrong."""
    return JsonResponse({"error": message}, status=400)


def _image_urls_problem(urls: object) -> str | None:
    """Return what is wrong with a ready callback's image URLs, or None.

    Args:
        urls: The ``image_urls`` value as posted.

    Returns:
        An error message, or None when they are five https URLs under
        ``SOCIAL_IMAGE_BASE_URL``, which the caller has checked is set.

    """
    if not isinstance(urls, list) or len(urls) != SLIDE_COUNT:
        return f"image_urls must be a list of {SLIDE_COUNT} URLs"
    base = settings.SOCIAL_IMAGE_BASE_URL.rstrip("/")
    for url in urls:
        if not isinstance(url, str):
            return "image_urls must be strings"
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname:
            return f"{url!r} is not an https URL"
        if not url.startswith(f"{base}/"):
            return f"{url!r} is not under SOCIAL_IMAGE_BASE_URL"
    return None


@require_GET
@require_render_token
def briefing_day(request: HttpRequest, day: str) -> HttpResponse:
    """Return the day's row, or the rotation's pick when it has none.

    Args:
        request: The render job's request.
        day: ``YYYY-MM-DD``.

    Returns:
        The row as JSON; 400 for a bad date.

    """
    try:
        target = datetime.date.fromisoformat(day)
    except ValueError:
        return _bad("not a date")
    post = SocialPost.objects.select_related("resort").filter(day=target).first()
    if post is not None:
        return JsonResponse(serialise(post))
    resort = rotation.pick_resort(target)
    slug = resort.slug if resort else None
    return JsonResponse(
        {
            "id": None,
            "day": target.isoformat(),
            "status": None,
            "held": False,
            "resort": slug,
            "slides": _slide_paths(slug, target) if slug else [],
            "image_urls": [],
            "caption": "",
            "preview": True,
        }
    )


@require_POST
@require_render_token
def briefing_ready(request: HttpRequest, pk: int) -> HttpResponse:
    """Record the uploaded images: ``PENDING → READY``.

    Args:
        request: ``{"image_urls": [...]}``.
        pk: The row.

    Returns:
        The row as JSON; 400 for a bad body, 404 for no row, 409 when the
        row is past ``PENDING`` or ``SOCIAL_IMAGE_BASE_URL`` is not set.

    """
    if not settings.SOCIAL_IMAGE_BASE_URL.rstrip("/"):
        logger.error("Social briefing: ready refused, SOCIAL_IMAGE_BASE_URL is not set")
        return JsonResponse(
            {"error": "SOCIAL_IMAGE_BASE_URL is not set; no image URL can be accepted"},
            status=409,
        )
    body = _body(request)
    if body is None:
        return _bad("body must be a JSON object")
    urls = body.get("image_urls")
    problem = _image_urls_problem(urls)
    if problem:
        return _bad(problem)
    try:
        outcome = briefing_post.mark_ready(pk, urls)  # type: ignore[arg-type]
    except SocialPost.DoesNotExist:
        return JsonResponse({"error": "no such post"}, status=404)
    except TransitionRefused as exc:
        return JsonResponse({"error": str(exc), **serialise(exc.post)}, status=409)
    return JsonResponse(serialise(outcome.post))


@require_POST
@require_render_token
def briefing_failed(request: HttpRequest, pk: int) -> HttpResponse:
    """Record that the images could not be made, at ``RENDER``; stays ``PENDING``.

    Args:
        request: ``{"stage": "render", "message": "..."}``.
        pk: The row.

    Returns:
        The row as JSON; 400 for a bad body, 404 for no row, 409 when the
        row is past ``PENDING``.

    """
    body = _body(request)
    if body is None:
        return _bad("body must be a JSON object")
    if str(body.get("stage", "")).lower() != "render":
        return _bad('stage must be "render"')
    message = body.get("message")
    if not isinstance(message, str) or not message.strip():
        return _bad("message must be a non-empty string")
    try:
        outcome = briefing_post.mark_render_failed(
            pk, message.strip()[:MAX_MESSAGE_LENGTH]
        )
    except SocialPost.DoesNotExist:
        return JsonResponse({"error": "no such post"}, status=404)
    except TransitionRefused as exc:
        return JsonResponse({"error": str(exc), **serialise(exc.post)}, status=409)
    return JsonResponse(serialise(outcome.post))
