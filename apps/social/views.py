"""
apps/social/views.py — The social briefing's staff page (SNOW-1631).

- ``/_social/`` (``dashboard``): staff only. The last ``RECENT_DAYS`` days'
  posts, newest first, each with its five slides shown on the page (the
  uploaded images once there are any, else the slides drawn live from the
  day's bulletin), caption, status, Hold flag, error and live links. The
  newest day is drawn large, the rest small.
- ``partials/_social/<id>/<action>/`` (``post_action``): staff only, htmx
  only, ``POST`` only. ``hold``, ``release``, ``publish`` (Publish now),
  ``retry-facebook``, ``retry`` (a FAILED Instagram or Facebook step) and
  ``rerender`` (a READY row back to PENDING, to photograph again) each
  answer the row's partial with what happened.
  Publish now and Retry Facebook queue the publish on the task runner
  (``briefing_post.publish_now``), never posting on the request path.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST

from apps.core.admin_urls import staff_member_required
from apps.core.decorators import require_htmx
from apps.public.briefing_views import SLIDE_TEMPLATES
from apps.public.social_briefing import Briefing, build_briefing
from apps.social.models import SocialPost
from apps.social.services import briefing_post
from apps.social.services.briefing_post import Outcome

logger = logging.getLogger(__name__)

# How many days the staff page lists.
RECENT_DAYS = 14

ROW_TEMPLATE = "social/partials/_post_row.html"

# What each slide shows, by slide number, for its label under the slide.
SLIDE_LABELS = {
    1: _("Cover"),
    2: _("Snow"),
    3: _("Avalanche"),
    4: _("Weather"),
    5: _("Snowpack"),
}

# The row actions, by URL segment.
ACTIONS: dict[str, Callable[[int], Outcome]] = {
    "hold": briefing_post.hold,
    "release": briefing_post.release,
    "publish": briefing_post.publish_now,
    "retry-facebook": briefing_post.publish_now,
    "retry": briefing_post.publish_now,
    "rerender": briefing_post.rerender,
}


def _live_briefing(post: SocialPost) -> Briefing | None:
    """Return the briefing to draw ``post``'s slides from, or None.

    Only a row with a resort and no uploaded images is drawn live; once the
    render job has uploaded them, the images are what was (or will be)
    posted, so the page shows those.

    Args:
        post: The row, with its resort's region and location loaded.

    Returns:
        The day's ``Briefing``, or None with images, no resort or no
        bulletin.

    """
    if post.image_urls or post.resort is None:
        return None
    return build_briefing(post.resort, post.day)


def _slides(post: SocialPost, briefing: Briefing | None) -> list[dict[str, object]]:
    """Return the five slides to show for ``post``, in order.

    Each carries its number and label, and either the uploaded image's URL
    or the slide partial to draw live; empty when there is neither.

    Args:
        post: The row.
        briefing: The live briefing, from ``_live_briefing``.

    Returns:
        One dict per slide.

    """
    if post.image_urls:
        return [
            {"number": n, "label": SLIDE_LABELS.get(n, ""), "image_url": url}
            for n, url in enumerate(post.image_urls, start=1)
        ]
    if briefing is None:
        return []
    return [
        {"number": n, "label": SLIDE_LABELS[n], "template": template}
        for n, template in SLIDE_TEMPLATES.items()
    ]


def _row_context(
    post: SocialPost, notice: str = "", *, featured: bool = False
) -> dict[str, object]:
    """Return what the row partial needs for ``post``.

    Args:
        post: The row, with its resort's region and location loaded.
        notice: What the last action did, shown in the row.
        featured: Draw the row large: the newest day on the page.

    Returns:
        The partial's context.

    """
    status = SocialPost.STATUS
    briefing = _live_briefing(post)
    return {
        "post": post,
        "notice": notice,
        "featured": featured,
        "briefing": briefing,
        "slides": _slides(post, briefing),
        "can_hold": not post.held and post.status in {status.PENDING, status.READY},
        "can_publish": post.status == status.READY,
        "can_rerender": post.status == status.READY,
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
        {
            "rows": [
                _row_context(post, featured=index == 0)
                for index, post in enumerate(posts)
            ]
        },
    )


@staff_member_required
@require_htmx
@require_POST
def post_action(request: HttpRequest, pk: int, action: str) -> HttpResponse:
    """Run one row action and answer the row's partial.

    Args:
        request: The staff htmx ``POST``.
        pk: The row.
        action: ``hold``, ``release``, ``publish``, ``retry-facebook``,
            ``retry`` or ``rerender``.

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
    post = SocialPost.objects.with_resort().get(pk=pk)
    featured = not SocialPost.objects.filter(day__gt=post.day).exists()
    return render(
        request,
        ROW_TEMPLATE,
        {"row": _row_context(post, outcome.message, featured=featured)},
    )
