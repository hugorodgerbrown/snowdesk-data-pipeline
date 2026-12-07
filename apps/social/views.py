"""
apps/social/views.py — The social briefing's staff page (SNOW-1631).

- ``/_social/`` (``dashboard``): staff only. The last ``RECENT_DAYS`` days'
  posts, newest first, each with its slides (the uploaded images once
  ``READY``, else links to the slide pages), caption, status, Hold flag,
  error and live links.
- ``partials/_social/<id>/<action>/`` (``post_action``): staff only, htmx
  only, ``POST`` only. ``hold``, ``release``, ``publish`` (Publish now),
  ``retry-facebook`` and ``retry`` (a FAILED Instagram or Facebook step)
  each answer the row's partial with what happened.
  Publish now and Retry Facebook queue the publish on the task runner
  (``briefing_post.publish_now``), never posting on the request path.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST

from apps.core.admin_urls import staff_member_required
from apps.core.decorators import require_htmx
from apps.public.social_briefing import SLIDE_COUNT
from apps.social.models import SocialPost
from apps.social.services import briefing_post
from apps.social.services.briefing_post import Outcome

logger = logging.getLogger(__name__)

# How many days the staff page lists.
RECENT_DAYS = 14

ROW_TEMPLATE = "social/partials/_post_row.html"

# The row actions, by URL segment.
ACTIONS: dict[str, Callable[[int], Outcome]] = {
    "hold": briefing_post.hold,
    "release": briefing_post.release,
    "publish": briefing_post.publish_now,
    "retry-facebook": briefing_post.publish_now,
    "retry": briefing_post.publish_now,
}


def _row_context(post: SocialPost, notice: str = "") -> dict[str, object]:
    """Return what the row partial needs for ``post``.

    Args:
        post: The row, with its resort loaded.
        notice: What the last action did, shown in the row.

    Returns:
        The partial's context.

    """
    status = SocialPost.STATUS
    return {
        "post": post,
        "notice": notice,
        "slide_numbers": range(1, SLIDE_COUNT + 1),
        "can_hold": not post.held and post.status in {status.PENDING, status.READY},
        "can_publish": post.status == status.READY,
        "can_retry_facebook": post.status == status.PARTIAL,
        "can_retry": briefing_post.is_retriable(post),
    }


@staff_member_required
def dashboard(request: HttpRequest) -> HttpResponse:
    """Render the last ``RECENT_DAYS`` posts, newest day first.

    Args:
        request: The staff request.

    Returns:
        The staff page.

    """
    posts = list(SocialPost.objects.recent(RECENT_DAYS))
    return render(
        request,
        "social/dashboard.html",
        {"rows": [_row_context(post) for post in posts]},
    )


@staff_member_required
@require_htmx
@require_POST
def post_action(request: HttpRequest, pk: int, action: str) -> HttpResponse:
    """Run one row action and answer the row's partial.

    Args:
        request: The staff htmx ``POST``.
        pk: The row.
        action: ``hold``, ``release``, ``publish``, ``retry-facebook`` or
            ``retry``.

    Returns:
        The row partial, carrying the action's message.

    Raises:
        Http404: Unknown action or row.

    """
    handler = ACTIONS.get(action)
    if handler is None:
        raise Http404("No such action")
    try:
        outcome = handler(pk)
    except SocialPost.DoesNotExist as exc:
        raise Http404("No such post") from exc
    logger.info(
        "social: %s pressed %s on post %s: %s",
        request.user,
        action,
        pk,
        outcome.message,
    )
    post = SocialPost.objects.select_related("resort").get(pk=pk)
    return render(request, ROW_TEMPLATE, {"row": _row_context(post, outcome.message)})
