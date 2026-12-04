"""
apps/feedback/views.py — The feedback page and its thank-you (SNOW-1503).

``feedback`` is a full page with a plain POST, not an HTMX fragment: it is
reached from the footer of every page, the map's Help menu and alert
emails, and a form that needs no script works on all of them.

Where the reader came from travels as ``?from=`` on every link to the page
(the footer and menus add it), then as a hidden field. It is kept only when
it is a same-site path; otherwise the Referer's path stands in, and
otherwise nothing. The thank-you page links back to it, so sending
feedback never strands anyone. A ``from`` that is itself a sign-in or
feedback URL, an old chain a crawler replays, is answered with a permanent
redirect to the unwrapped URL (``apps.core.http.nested_origin_url``).
``from`` is navigation only: it is not stored with the message (SNOW-1602).

Spam: a filled-in honeypot or a missing or forged ``started`` token gets
the same redirect as a real message and stores nothing; a form sent faster
than a person writes comes back asking for Send again
(apps/feedback/forms.py). Two rate limits per IP, a burst limit and an
hourly one, give the page back with a plain sentence and status 429.
"""

from __future__ import annotations

import logging
from urllib.parse import urlsplit

from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponsePermanentRedirect,
    HttpResponseRedirect,
)
from django.shortcuts import render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit

from apps.core.http import nested_origin_url
from apps.feedback.forms import FeedbackForm
from apps.feedback.services import submit_feedback
from apps.public.release import release_label

logger = logging.getLogger(__name__)

# Submissions per IP before the form says "slow down": a burst limit, and
# an hourly one that a script working slowly still meets.
FEEDBACK_RATE: str = "5/m"
FEEDBACK_HOURLY_RATE: str = "20/h"

# The longest ``from`` path kept.
_PAGE_MAX: int = 500

# Paths that are never a page a reader was on. A request the service worker
# re-issues carries ``/sw.js`` as its Referer, so without this the
# thank-you page's "Back to where you were" opened the worker's source.
_NOT_A_PAGE: tuple[str, ...] = (
    "/sw.js",
    "/sw-kill.js",
    "/manifest.webmanifest",
    "/static/",
    "/api/",
    "/partials/",
)


def safe_from_path(request: HttpRequest, candidate: str | None) -> str:
    """Return ``candidate`` when it is a same-site path, else blank.

    A full URL on this host is reduced to its path and query; anything on
    another host, any scheme-relative ``//host`` and anything that does not
    start with ``/`` is dropped. The feedback pages themselves are dropped
    too, so "back" never leads back to the form, and so is anything that is
    not a page (``_NOT_A_PAGE``: the service worker, static files, the API
    and HTMX partials).

    Args:
        request: The current request, for the allowed host.
        candidate: The raw ``from`` value or Referer.

    Returns:
        A path such as ``/map/?d=2026-12-01``, or ``""``.

    """
    if not candidate:
        return ""
    if not url_has_allowed_host_and_scheme(
        candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return ""
    parts = urlsplit(candidate)
    path = parts.path
    if not path.startswith("/") or path.startswith("//"):
        return ""
    if path.startswith(reverse("feedback:feedback")):
        return ""
    if path.startswith(_NOT_A_PAGE):
        return ""
    full = f"{path}?{parts.query}" if parts.query else path
    return full[:_PAGE_MAX]


def _account_email(request: HttpRequest) -> str:
    """Return the signed-in reader's email, lowercased, or blank.

    Args:
        request: The current request.

    Returns:
        The account's email address, or ``""`` for a signed-out reader.

    """
    if not request.user.is_authenticated:
        return ""
    return (request.user.email or "").strip().lower()


@require_http_methods(["GET", "POST"])
@ratelimit(key="ip", rate=FEEDBACK_RATE, method="POST", block=False)
@ratelimit(key="ip", rate=FEEDBACK_HOURLY_RATE, method="POST", block=False)
def feedback(request: HttpRequest) -> HttpResponse:
    """Show the feedback form, or take a message and say thanks.

    Args:
        request: The incoming request.

    Returns:
        The page (200, 400 with errors, 429 when rate-limited), a
        redirect to the thank-you page, or a permanent redirect to the
        clean URL when ``from`` names a sign-in or feedback page.

    """
    if clean := nested_origin_url(request):
        return HttpResponsePermanentRedirect(clean)
    account_email = _account_email(request)
    status = 200
    rate_limited = False

    if request.method == "POST":
        from_path = safe_from_path(request, request.POST.get("from"))
        form = FeedbackForm(request.POST, account_email=account_email)
        if getattr(request, "limited", False):
            rate_limited = True
            status = 429
        elif form.is_valid():
            if not form.is_bot:
                submit_feedback(
                    message=form.cleaned_data["message"],
                    email=form.cleaned_data["email"],
                    user=request.user if request.user.is_authenticated else None,
                    release=release_label(),
                    user_agent=request.headers.get("User-Agent", ""),
                )
            else:
                logger.info("Feedback looked automated; discarded")
            thanks = reverse("feedback:thanks")
            if from_path:
                thanks = f"{thanks}?{urlencode({'from': from_path})}"
            return HttpResponseRedirect(thanks)
        else:
            status = 400
    else:
        from_path = safe_from_path(
            request, request.GET.get("from") or request.headers.get("Referer")
        )
        form = FeedbackForm(account_email=account_email)

    return render(
        request,
        "feedback/feedback.html",
        {
            "form": form,
            "from_path": from_path,
            "account_email": account_email,
            "rate_limited": rate_limited,
        },
        status=status,
    )


@require_http_methods(["GET"])
def thanks(request: HttpRequest) -> HttpResponse:
    """Thank the reader and offer the way back to where they were.

    Args:
        request: The incoming request.

    Returns:
        The thank-you page, or a permanent redirect to the clean URL when
        ``from`` names a sign-in or feedback page.

    """
    if clean := nested_origin_url(request):
        return HttpResponsePermanentRedirect(clean)
    return render(
        request,
        "feedback/thanks.html",
        {"from_path": safe_from_path(request, request.GET.get("from"))},
    )
